#!/usr/bin/env python

import copy
import doctest
import io
import json
import os
import runpy
import shlex
import subprocess
import sys
import tempfile
import textwrap
import unittest
from collections import defaultdict
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import jsonpointer
from jsonpointer import resolve_pointer, EndOfList, JsonPointerException, \
    JsonPointer, set_pointer


class SpecificationTests(unittest.TestCase):
    """ Tests all examples from the JSON Pointer specification """

    def test_example(self):
        doc = {
            "foo": ["bar", "baz"],
            "": 0,
            "a/b": 1,
            "c%d": 2,
            "e^f": 3,
            "g|h": 4,
            "i\\j": 5,
            "k\"l": 6,
            " ": 7,
            "m~n": 8
        }

        self.assertEqual(resolve_pointer(doc, ""), doc)
        self.assertEqual(resolve_pointer(doc, "/foo"), ["bar", "baz"])
        self.assertEqual(resolve_pointer(doc, "/foo/0"), "bar")
        self.assertEqual(resolve_pointer(doc, "/"), 0)
        self.assertEqual(resolve_pointer(doc, "/a~1b"), 1)
        self.assertEqual(resolve_pointer(doc, "/c%d"), 2)
        self.assertEqual(resolve_pointer(doc, "/e^f"), 3)
        self.assertEqual(resolve_pointer(doc, "/g|h"), 4)
        self.assertEqual(resolve_pointer(doc, "/i\\j"), 5)
        self.assertEqual(resolve_pointer(doc, "/k\"l"), 6)
        self.assertEqual(resolve_pointer(doc, "/ "), 7)
        self.assertEqual(resolve_pointer(doc, "/m~0n"), 8)

    def test_eol(self):
        doc = {
            "foo": ["bar", "baz"]
        }

        self.assertTrue(isinstance(resolve_pointer(doc, "/foo/-"), EndOfList))
        self.assertRaises(JsonPointerException, resolve_pointer, doc, "/foo/-/1")

    def test_round_trip(self):
        paths = [
            "",
            "/foo",
            "/foo/0",
            "/",
            "/a~1b",
            "/c%d",
            "/e^f",
            "/g|h",
            "/i\\j",
            "/k\"l",
            "/ ",
            "/m~0n",
            '/\xee',
        ]
        for path in paths:
            ptr = JsonPointer(path)
            self.assertEqual(path, ptr.path)

            parts = ptr.get_parts()
            self.assertEqual(parts, ptr.parts)
            new_ptr = JsonPointer.from_parts(parts)
            self.assertEqual(ptr, new_ptr)

    def test_escaped_tilde_is_not_decoded_twice(self):
        # RFC 6901 section 4: decode ~1 before ~0, so ~01 becomes ~1, not /.
        pointer = JsonPointer('/~01')
        self.assertEqual(pointer.parts, ['~1'])
        self.assertEqual(JsonPointer.from_parts(pointer.parts).path, '/~01')

        doc = {'~1': 'tilde member', '/': 'slash member'}
        self.assertEqual(resolve_pointer(doc, '/~01'), 'tilde member')
        set_pointer(doc, '/~01', 'updated')
        self.assertEqual(doc, {'~1': 'updated', '/': 'slash member'})

    def test_unicode_members_are_matched_without_normalization(self):
        # RFC 6901 section 4 requires exact matching without Unicode normalization.
        composed = '\u00e9'
        decomposed = 'e\u0301'
        doc = {composed: 'composed', decomposed: 'decomposed'}

        for member, value in doc.items():
            with self.subTest(member=member):
                pointer = JsonPointer.from_parts([member])
                self.assertEqual(pointer.parts, [member])
                self.assertEqual(JsonPointer(pointer.path).parts, [member])
                self.assertEqual(pointer.resolve(doc), value)

                updated = pointer.set(doc, 'changed', inplace=False)
                self.assertEqual(updated[member], 'changed')
                other = decomposed if member == composed else composed
                self.assertEqual(updated[other], doc[other])
                self.assertEqual(doc[member], value)

    def test_unicode_normalization_does_not_make_a_missing_member_match(self):
        doc = {'\u00e9': 'composed'}
        pointer = JsonPointer('/e\u0301')
        fallback = object()

        self.assertIs(pointer.resolve(doc, default=fallback), fallback)
        with self.assertRaises(JsonPointerException):
            pointer.resolve(doc)
        self.assertEqual(doc, {'\u00e9': 'composed'})

    def test_percent_encoded_member_names_stay_literal(self):
        for literal, decoded in [('a%2Fb', 'a/b'), ('%7E1', '~1'), ('%25', '%')]:
            with self.subTest(member=literal):
                doc = {literal: 'literal', decoded: 'decoded'}
                pointer = JsonPointer.from_parts([literal])
                self.assertEqual(pointer.path, '/' + literal)
                self.assertEqual(JsonPointer(pointer.path).resolve(doc), 'literal')

                updated = pointer.set(doc, 'changed', inplace=False)
                self.assertEqual(updated, {literal: 'changed', decoded: 'decoded'})
                self.assertEqual(doc, {literal: 'literal', decoded: 'decoded'})

    def test_str_and_repr(self):
        paths = [
            ("", "", "JsonPointer('')"),
            ("/foo", "/foo", "JsonPointer('/foo')"),
            ("/foo/0", "/foo/0", "JsonPointer('/foo/0')"),
            ("/", "/", "JsonPointer('/')"),
            ("/a~1b", "/a~1b", "JsonPointer('/a~1b')"),
            ("/c%d", "/c%d", "JsonPointer('/c%d')"),
            ("/e^f", "/e^f", "JsonPointer('/e^f')"),
            ("/g|h", "/g|h", "JsonPointer('/g|h')"),
            ("/i\\j", "/i\\j", "JsonPointer('/i\\\\j')"),
            ("/k\"l", "/k\"l", "JsonPointer('/k\"l')"),
            ("/ ", "/ ", "JsonPointer('/ ')"),
            ("/m~0n", "/m~0n", "JsonPointer('/m~0n')"),
        ]
        for path, ptr_str, ptr_repr in paths:
            ptr = JsonPointer(path)
            self.assertEqual(path, ptr.path)
            self.assertEqual(ptr_str, str(ptr))
            self.assertEqual(ptr_repr, repr(ptr))

        path = "/\xee"
        ptr_str = "/\xee"
        ptr_repr = "JsonPointer('/\xee')"
        ptr = JsonPointer(path)
        self.assertEqual(path, ptr.path)
        self.assertEqual(ptr_str, str(ptr))
        self.assertEqual(ptr_repr, repr(ptr))

        self.assertIsInstance(str(ptr), str)
        self.assertIsInstance(repr(ptr), str)

    def test_parts(self):
        paths = [
            ("", []),
            ("/foo", ['foo']),
            ("/foo/0", ['foo', '0']),
            ("/", ['']),
            ("/a~1b", ['a/b']),
            ("/c%d", ['c%d']),
            ("/e^f", ['e^f']),
            ("/g|h", ['g|h']),
            ("/i\\j", ['i\\j']),
            ("/k\"l", ['k"l']),
            ("/ ", [' ']),
            ("/m~0n", ['m~n']),
            ('/\xee', ['\xee']),
        ]
        for path in paths:
            ptr = JsonPointer(path[0])
            self.assertEqual(ptr.get_parts(), path[1])


class ComparisonTests(unittest.TestCase):

    def setUp(self):
        self.ptr1 = JsonPointer("/a/b/c")
        self.ptr2 = JsonPointer("/a/b")
        self.ptr3 = JsonPointer("/b/c")

    def test_eq_hash(self):
        p1 = JsonPointer("/something/1/b")
        p2 = JsonPointer("/something/1/b")
        p3 = JsonPointer("/something/1.0/b")

        self.assertEqual(p1, p2)
        self.assertNotEqual(p1, p3)
        self.assertNotEqual(p2, p3)

        self.assertEqual(hash(p1), hash(p2))
        self.assertNotEqual(hash(p1), hash(p3))
        self.assertNotEqual(hash(p2), hash(p3))

        # a pointer compares not-equal to objects of other types
        self.assertFalse(p1 == "/something/1/b")

    def test_other_types_remain_unequal(self):
        for other in ["/a/b/c", None, 1, object()]:
            for left, right in [(self.ptr1, other), (other, self.ptr1)]:
                with self.subTest(left=left, right=right):
                    self.assertFalse(left == right)
                    self.assertTrue(left != right)

    def test_reflected_equality(self):
        for left, right in [(self.ptr1, mock.ANY), (mock.ANY, self.ptr1)]:
            with self.subTest(left=left, right=right):
                self.assertTrue(left == right)

    def test_reflected_inequality(self):
        for left, right in [(self.ptr1, mock.ANY), (mock.ANY, self.ptr1)]:
            with self.subTest(left=left, right=right):
                self.assertFalse(left != right)

    def test_contains(self):
        self.assertTrue(self.ptr1.contains(self.ptr2))
        self.assertTrue(self.ptr1.contains(self.ptr1))
        self.assertFalse(self.ptr1.contains(self.ptr3))

    def test_contains_magic(self):
        self.assertTrue(self.ptr2 in self.ptr1)
        self.assertTrue(self.ptr1 in self.ptr1)
        self.assertFalse(self.ptr3 in self.ptr1)

    def test_join(self):
        ptr12a = self.ptr1.join(self.ptr2)
        self.assertEqual(ptr12a.path, "/a/b/c/a/b")

        ptr12b = self.ptr1.join(self.ptr2.parts)
        self.assertEqual(ptr12b.path, "/a/b/c/a/b")

        ptr12c = self.ptr1.join(self.ptr2.parts[0:1])
        self.assertEqual(ptr12c.path, "/a/b/c/a")

        ptr12d = self.ptr1.join("/a/b")
        self.assertEqual(ptr12d.path, "/a/b/c/a/b")

        ptr12e = self.ptr1.join(["a", "b"])
        self.assertEqual(ptr12e.path, "/a/b/c/a/b")

        self.assertRaises(JsonPointerException, self.ptr1.join, 0)

    def test_join_chains_original_error(self):
        with self.assertRaises(JsonPointerException) as caught:
            self.ptr1.join(0)
        self.assertIsInstance(caught.exception.__cause__, TypeError)

    def test_join_magic(self):
        ptr12a = self.ptr1 / self.ptr2
        self.assertEqual(ptr12a.path, "/a/b/c/a/b")

        ptr12b = self.ptr1 / self.ptr2.parts
        self.assertEqual(ptr12b.path, "/a/b/c/a/b")

        ptr12c = self.ptr1 / self.ptr2.parts[0:1]
        self.assertEqual(ptr12c.path, "/a/b/c/a")

        ptr12d = self.ptr1 / "/a/b"
        self.assertEqual(ptr12d.path, "/a/b/c/a/b")

        ptr12e = self.ptr1 / ["a", "b"]
        self.assertEqual(ptr12e.path, "/a/b/c/a/b")

    def test_join_preserves_control_flow_exceptions(self):
        for exception_type in (KeyboardInterrupt, SystemExit, GeneratorExit):
            with self.subTest(exception_type=exception_type):
                error = exception_type()

                def parts():
                    yield 'valid'
                    raise error

                with self.assertRaises(exception_type) as caught:
                    self.ptr1.join(parts())
                self.assertIs(caught.exception, error)

    def test_join_subclass(self):
        class Pointer(JsonPointer):
            pass

        class OtherPointer(JsonPointer):
            pass

        ptr = Pointer("/a~1b")
        suffixes = [JsonPointer("/m~0n"), Pointer("/m~0n"),
                    OtherPointer("/m~0n"), "/m~0n", ["m~n"]]
        for suffix in suffixes:
            with self.subTest(suffix=suffix):
                joined = ptr.join(suffix)
                self.assertIs(type(joined), Pointer)
                self.assertEqual(joined.path, "/a~1b/m~0n")
        self.assertEqual(ptr.path, "/a~1b")

    def test_join_magic_subclass(self):
        class Pointer(JsonPointer):
            pass

        ptr = Pointer("/a") / JsonPointer("/b") / ["c"]
        self.assertIs(type(ptr), Pointer)
        self.assertEqual(ptr.path, "/a/b/c")


class WrongInputTests(unittest.TestCase):

    def test_no_start_slash(self):
        # an exception is raised when the pointer string does not start with /
        self.assertRaises(JsonPointerException, JsonPointer, 'some/thing')

    def test_invalid_index(self):
        # 'a' is not a valid list index
        doc = [0, 1, 2]
        self.assertRaises(JsonPointerException, resolve_pointer, doc, '/a')

    def test_oob(self):
        # this list does not have 10 members
        doc = [0, 1, 2]
        self.assertRaises(JsonPointerException, resolve_pointer, doc, '/10')

    def test_trailing_escape(self):
        self.assertRaises(JsonPointerException, JsonPointer, '/foo/bar~')

    def test_invalid_escape(self):
        self.assertRaises(JsonPointerException, JsonPointer, '/foo/bar~2')

    def test_leading_zero(self):
        doc = [0, 1, 2]
        self.assertRaises(JsonPointerException, resolve_pointer, doc, '/01')

    def test_string_not_indexable(self):
        doc = {"foo": "should-not-be-indexable"}
        self.assertRaises(JsonPointerException, resolve_pointer, doc, "/foo/0")

        ptr = JsonPointer("/foo/0")
        self.assertRaises(JsonPointerException, ptr.resolve, doc)


@unittest.skipUnless(hasattr(sys, 'get_int_max_str_digits'),
                     'Integer string conversion limits are not available')
class PairwiseTests(unittest.TestCase):

    def test_pairwise_is_deprecated(self):
        for items, expected in (([], []), ([1], []),
                                ([1, 2, 3, 4], [(1, 2), (2, 3), (3, 4)])):
            with self.subTest(items=items):
                with self.assertWarns(DeprecationWarning):
                    result = jsonpointer.pairwise(items)
                self.assertEqual(list(result), expected)


class LargeIndexTests(unittest.TestCase):

    def setUp(self):
        limit = sys.get_int_max_str_digits()
        if not limit:
            self.skipTest('Integer string conversion limit is disabled')
        self.token = '1' * (limit + 1)
        self.pointer = '/' + self.token

    def test_resolve_large_index(self):
        self.assertRaises(JsonPointerException, resolve_pointer,
                          [0], self.pointer)

    def test_resolve_large_index_default(self):
        default = object()
        self.assertIs(resolve_pointer([0], self.pointer, default), default)
        self.assertIs(resolve_pointer({'items': [0]},
                                      '/items' + self.pointer, default),
                      default)

    def test_to_last_large_index(self):
        self.assertRaises(JsonPointerException,
                          JsonPointer(self.pointer).to_last, [0])

    def test_set_large_index(self):
        for inplace in (True, False):
            with self.subTest(inplace=inplace):
                doc = [0]
                self.assertRaises(JsonPointerException, set_pointer,
                                  doc, self.pointer, 1, inplace=inplace)
                self.assertEqual(doc, [0])

    def test_large_numeric_object_member(self):
        doc = {self.token: 'old'}
        self.assertEqual(resolve_pointer(doc, self.pointer), 'old')
        set_pointer(doc, self.pointer, 'new')
        self.assertEqual(doc, {self.token: 'new'})


class ToLastTests(unittest.TestCase):

    def test_empty_path(self):
        doc = {'a': [1, 2, 3]}
        ptr = JsonPointer('')
        last, nxt = ptr.to_last(doc)
        self.assertEqual(doc, last)
        self.assertTrue(nxt is None)

    def test_path(self):
        doc = {'a': [{'b': 1, 'c': 2}, 5]}
        ptr = JsonPointer('/a/0/b')
        last, nxt = ptr.to_last(doc)
        self.assertEqual(last, {'b': 1, 'c': 2})
        self.assertEqual(nxt, 'b')


class SetTests(unittest.TestCase):

    def test_set(self):
        doc = {
            "foo": ["bar", "baz"],
            "": 0,
            "a/b": 1,
            "c%d": 2,
            "e^f": 3,
            "g|h": 4,
            "i\\j": 5,
            "k\"l": 6,
            " ": 7,
            "m~n": 8
        }
        origdoc = copy.deepcopy(doc)

        # inplace=False
        newdoc = set_pointer(doc, "/foo/1", "cod", inplace=False)
        self.assertEqual(resolve_pointer(newdoc, "/foo/1"), "cod")

        self.assertEqual(len(doc["foo"]), 2)
        newdoc = set_pointer(doc, "/foo/-", "xyz", inplace=False)
        self.assertEqual(resolve_pointer(newdoc, "/foo/2"), "xyz")
        self.assertEqual(len(doc["foo"]), 2)
        self.assertEqual(len(newdoc["foo"]), 3)

        newdoc = set_pointer(doc, "/", 9, inplace=False)
        self.assertEqual(resolve_pointer(newdoc, "/"), 9)

        newdoc = set_pointer(doc, "/fud", {}, inplace=False)
        newdoc = set_pointer(newdoc, "/fud/gaw", [1, 2, 3], inplace=False)
        self.assertEqual(resolve_pointer(newdoc, "/fud"), {'gaw': [1, 2, 3]})

        newdoc = set_pointer(doc, "", 9, inplace=False)
        self.assertEqual(newdoc, 9)

        self.assertEqual(doc, origdoc)

        # inplace=True
        set_pointer(doc, "/foo/1", "cod")
        self.assertEqual(resolve_pointer(doc, "/foo/1"), "cod")

        self.assertEqual(len(doc["foo"]), 2)
        set_pointer(doc, "/foo/-", "xyz")
        self.assertEqual(resolve_pointer(doc, "/foo/2"), "xyz")
        self.assertEqual(len(doc["foo"]), 3)

        set_pointer(doc, "/", 9)
        self.assertEqual(resolve_pointer(doc, "/"), 9)

        self.assertRaises(JsonPointerException, set_pointer, doc, "/fud/gaw", 9)

        set_pointer(doc, "/fud", {})
        set_pointer(doc, "/fud/gaw", [1, 2, 3])
        self.assertEqual(resolve_pointer(doc, "/fud"), {'gaw': [1, 2, 3]})

        self.assertRaises(JsonPointerException, set_pointer, doc, "", 9)

    def test_set_create(self):
        doc = {}
        set_pointer(doc, "/cat/name", "whiskers", create=True)
        self.assertEqual(doc, {"cat": {"name": "whiskers"}})

        doc = {"cities": {"NewYork": "0"}}
        set_pointer(doc, "/cities/LosAngeles/population", "4mln", create=True)
        self.assertEqual(doc, {"cities": {
            "NewYork": "0",
            "LosAngeles": {"population": "4mln"},
        }})

        # existing members are kept
        set_pointer(doc, "/cities/LosAngeles/area", 1302, create=True)
        self.assertEqual(doc["cities"]["LosAngeles"],
                         {"population": "4mln", "area": 1302})

    def test_set_create_not_inplace(self):
        doc = {"a": {}}
        newdoc = set_pointer(doc, "/a/b/c", 1, inplace=False, create=True)
        self.assertEqual(newdoc, {"a": {"b": {"c": 1}}})
        self.assertEqual(doc, {"a": {}})

    def test_set_create_list(self):
        doc = {"foo": []}
        set_pointer(doc, "/foo/-/bar", 1, create=True)
        self.assertEqual(doc, {"foo": [{"bar": 1}]})

        set_pointer(doc, "/foo/1/bar", 2, create=True)
        self.assertEqual(doc, {"foo": [{"bar": 1}, {"bar": 2}]})

        set_pointer(doc, "/foo/0/baz", 3, create=True)
        self.assertEqual(doc, {"foo": [{"bar": 1, "baz": 3}, {"bar": 2}]})

        set_pointer(doc, "/foo/2", 4, create=True)
        self.assertEqual(doc, {"foo": [{"bar": 1, "baz": 3}, {"bar": 2}, 4]})

    def test_set_create_invalid(self):
        doc = {"foo": [1], "s": "str"}
        # indices past the end of a list can't be created
        self.assertRaises(JsonPointerException, set_pointer, doc,
                          "/foo/5/bar", 1, create=True)
        # nothing can be created inside a string
        self.assertRaises(JsonPointerException, set_pointer, doc,
                          "/s/bar/baz", 1, create=True)
        self.assertEqual(doc, {"foo": [1], "s": "str"})

    def test_set_create_immutable_sequence(self):
        doc = {"items": ()}
        self.assertRaises(JsonPointerException, set_pointer, doc,
                          "/items/0/leaf", 7, create=True)
        self.assertRaises(JsonPointerException, set_pointer, doc,
                          "/items/0", 7, create=True)
        self.assertRaises(JsonPointerException, set_pointer, doc,
                          "/items/-", 7)
        self.assertEqual(doc, {"items": ()})

    def test_set_create_off_by_default(self):
        doc = {}
        self.assertRaises(JsonPointerException, set_pointer, doc,
                          "/cat/name", "whiskers")
        self.assertEqual(doc, {})

    def test_set_sequence_append_invalid_type(self):
        for pointer, create in (("/items/0", False), ("/items/-", False),
                                ("/items/-", True), ("/items/1", True)):
            for inplace in (False, True):
                with self.subTest(pointer=pointer, create=create, inplace=inplace):
                    doc = {"items": bytearray([1])}
                    with self.assertRaisesRegex(JsonPointerException, "Invalid assignment target:"):
                        set_pointer(doc, pointer, "invalid", inplace=inplace, create=create)
                    self.assertEqual(doc, {"items": bytearray([1])})

    def test_set_create_sequence_append_invalid_child(self):
        for pointer in ("/items/-/leaf", "/items/1/leaf"):
            with self.subTest(pointer=pointer):
                doc = {"items": bytearray([1])}
                with self.assertRaisesRegex(JsonPointerException, "Invalid assignment target:"):
                    set_pointer(doc, pointer, 7, create=True)
                self.assertEqual(doc, {"items": bytearray([1])})

    def test_set_sequence_append_valid_type(self):
        for pointer, create in (("/items/-", False), ("/items/-", True),
                                ("/items/1", True)):
            for inplace in (False, True):
                with self.subTest(pointer=pointer, create=create, inplace=inplace):
                    doc = {"items": bytearray([1])}
                    result = set_pointer(doc, pointer, 2, inplace=inplace, create=create)
                    self.assertEqual(result, {"items": bytearray([1, 2])})
                    self.assertEqual(doc, result if inplace else {"items": bytearray([1])})


class AltTypesTests(unittest.TestCase):
    class Node(object):
        def __init__(self, name, parent=None):
            self.name = name
            self.parent = parent
            self.left = None
            self.right = None

        def set_left(self, node):
            node.parent = self
            self.left = node

        def set_right(self, node):
            node.parent = self
            self.right = node

        def __getitem__(self, key):
            if key == 'left':
                return self.left
            if key == 'right':
                return self.right

            raise KeyError("Only left and right supported")

        def __setitem__(self, key, val):
            if key == 'left':
                return self.set_left(val)
            if key == 'right':
                return self.set_right(val)

            raise KeyError("Only left and right supported: %s" % key)

    class mdict(object):
        def __init__(self, d):
            self._d = d

        def __getitem__(self, item):
            return self._d[item]

    mdict = mdict({'root': {'1': {'2': '3'}}})
    Node = Node

    def test_alttypes(self):
        Node = self.Node

        root = Node('root')
        root.set_left(Node('a'))
        root.left.set_left(Node('aa'))
        root.left.set_right(Node('ab'))
        root.set_right(Node('b'))
        root.right.set_left(Node('ba'))
        root.right.set_right(Node('bb'))

        self.assertEqual(resolve_pointer(root, '/left').name, 'a')
        self.assertEqual(resolve_pointer(root, '/left/right').name, 'ab')
        self.assertEqual(resolve_pointer(root, '/right').name, 'b')
        self.assertEqual(resolve_pointer(root, '/right/left').name, 'ba')

        newroot = set_pointer(root, '/left/right', Node('AB'), inplace=False)
        self.assertEqual(resolve_pointer(root, '/left/right').name, 'ab')
        self.assertEqual(resolve_pointer(newroot, '/left/right').name, 'AB')

        set_pointer(root, '/left/right', Node('AB'))
        self.assertEqual(resolve_pointer(root, '/left/right').name, 'AB')

    def test_mock_dict_sanity(self):
        doc = self.mdict
        default = None

        # TODO: Generate this automatically for any given object
        path_to_expected_value = {
            '/root/1': {'2': '3'},
            '/root': {'1': {'2': '3'}},
            '/root/1/2': '3',
        }

        for path, expected_value in path_to_expected_value.items():
            self.assertEqual(resolve_pointer(doc, path, default), expected_value)

    def test_mock_dict_returns_default(self):
        doc = self.mdict
        default = None

        path_to_expected_value = {
            '/foo': default,
            '/x/y/z/d': default
        }

        for path, expected_value in path_to_expected_value.items():
            self.assertEqual(resolve_pointer(doc, path, default), expected_value)

    def test_mock_dict_raises_key_error(self):
        doc = self.mdict
        self.assertRaises(JsonPointerException, resolve_pointer, doc, '/foo')
        self.assertRaises(JsonPointerException, resolve_pointer, doc, '/root/1/2/3/4')


class DefaultDictTests(unittest.TestCase):
    """Missing members of mappings with __missing__ must stay missing (#101)"""

    def test_resolve_missing_returns_default(self):
        doc = defaultdict(dict)
        self.assertEqual(resolve_pointer(doc, '/missing', 'SENTINEL'), 'SENTINEL')
        self.assertEqual(dict(doc), {})

    def test_resolve_missing_raises(self):
        doc = defaultdict(dict)
        self.assertRaises(JsonPointerException, resolve_pointer, doc, '/missing')
        self.assertEqual(dict(doc), {})

    def test_resolve_existing_member(self):
        doc = defaultdict(dict, {'foo': {'bar': 1}})
        self.assertEqual(resolve_pointer(doc, '/foo/bar'), 1)

    def test_set_without_create_raises(self):
        doc = defaultdict(dict)
        self.assertRaises(JsonPointerException, set_pointer, doc,
                          '/missing/child', 1)
        self.assertEqual(dict(doc), {})

    def test_set_with_create(self):
        doc = defaultdict(dict)
        set_pointer(doc, '/missing/child', 1, create=True)
        self.assertEqual(dict(doc), {'missing': {'child': 1}})


class CommandLineTests(unittest.TestCase):
    """ Tests the jsonpointer command line utility """

    ROOT = os.path.dirname(os.path.abspath(__file__))
    SCRIPT = os.path.join(ROOT, 'bin', 'jsonpointer')

    A_OUT = '[1, 2, 3]\n'
    B_OUT = '{"b": [1, 3, 4]}\n'

    def setUp(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.dir = tmpdir.name

        self._write('a.json', '{ "a": [1, 2, 3] }')
        self._write('b.json', '{ "a": {"b": [1, 3, 4]}, "b": 1 }')
        self._write('ptr.txt', '/a\n')

    def _write(self, name, content):
        with open(os.path.join(self.dir, name), 'w', encoding='utf-8') as f:
            f.write(content)

    def _run(self, *args, utf8=True):
        env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='1')
        if not utf8:
            # Keep pipes in UTF-8 while exercising locale-dependent file I/O.
            env.update(PYTHONUTF8='0', PYTHONIOENCODING='utf-8',
                       LC_ALL='C', PYTHONCOERCECLOCALE='0')
        return subprocess.run([sys.executable, self.SCRIPT] + list(args),
                              cwd=self.dir, env=env, capture_output=True,
                              encoding='utf-8')

    def _run_with_retained_files(self, *args):
        cli = runpy.run_path(self.SCRIPT)
        opened = []
        original_open = open

        def retain_file(*args, **kwargs):
            file_obj = original_open(*args, **kwargs)
            opened.append(file_obj)
            self.addCleanup(file_obj.close)
            return file_obj

        with mock.patch.object(sys, 'argv', [self.SCRIPT] + list(args)), \
                mock.patch('builtins.open', side_effect=retain_file), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            try:
                return cli['resolve_files']()
            finally:
                self.assertTrue(opened)
                self.assertTrue(all(file_obj.closed for file_obj in opened))

    def test_closes_json_inputs(self):
        self.assertTrue(self._run_with_retained_files(
            '/a', os.path.join(self.dir, 'a.json'),
            os.path.join(self.dir, 'b.json')))

    def test_closes_pointer_file(self):
        self.assertTrue(self._run_with_retained_files(
            '-f', os.path.join(self.dir, 'ptr.txt'),
            os.path.join(self.dir, 'a.json')))

    def test_closes_invalid_pointer_file(self):
        self._write('invalid-pointer.txt', 'missing-leading-slash')
        with self.assertRaises(SystemExit) as caught:
            self._run_with_retained_files(
                '-f', os.path.join(self.dir, 'invalid-pointer.txt'),
                os.path.join(self.dir, 'a.json'))
        self.assertEqual(caught.exception.code, 2)

    def test_closes_pointer_file_after_decoding_error(self):
        path = os.path.join(self.dir, 'invalid-pointer.txt')
        with open(path, 'wb') as f:
            f.write(b'/\xff')
        with self.assertRaises(SystemExit) as caught:
            self._run_with_retained_files(
                '-f', path, os.path.join(self.dir, 'a.json'))
        self.assertEqual(caught.exception.code, 2)

    def test_pointer_decoding_error_keeps_stdin_open(self):
        cli = runpy.run_path(self.SCRIPT)
        stdin = io.TextIOWrapper(io.BytesIO(b'/\xff'), encoding='utf-8')
        self.addCleanup(stdin.close)
        args = [self.SCRIPT, '-f', '-', os.path.join(self.dir, 'a.json')]
        with mock.patch.object(sys, 'argv', args), \
                mock.patch.object(sys, 'stdin', stdin), \
                mock.patch('builtins.open') as open_file, \
                redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                cli['resolve_files']()
            self.assertEqual(caught.exception.code, 2)
            open_file.assert_not_called()
        self.assertFalse(stdin.closed)

    def test_closes_inputs_after_json_errors(self):
        self._write('invalid.json', '{"a": }')
        with self.assertRaises(json.JSONDecodeError):
            self._run_with_retained_files('/a', os.path.join(self.dir, 'invalid.json'))
        self.assertFalse(self._run_with_retained_files(
            '--continue-on-error', '/a', os.path.join(self.dir, 'invalid.json'),
            os.path.join(self.dir, 'a.json')))

    def test_keeps_stdin_open(self):
        cli = runpy.run_path(self.SCRIPT)
        for args, content in ((['/a', '-'], '{"a": 1}'),
                              (['-f', '-', os.path.join(self.dir, 'a.json')], '/a\n')):
            with self.subTest(args=args):
                stdin = io.StringIO(content)
                self.addCleanup(stdin.close)
                with mock.patch.object(sys, 'argv', [self.SCRIPT] + args), \
                        mock.patch.object(sys, 'stdin', stdin), \
                        redirect_stdout(io.StringIO()):
                    self.assertTrue(cli['resolve_files']())
                self.assertFalse(stdin.closed)

    def test_keyboard_interrupt_exit_status(self):
        cli = runpy.run_path(self.SCRIPT)
        args = [self.SCRIPT, '/a', os.path.join(self.dir, 'a.json')]
        with mock.patch.object(sys, 'argv', args), \
                mock.patch('json.loads', side_effect=KeyboardInterrupt):
            with self.assertRaises(SystemExit) as caught:
                cli['main']()
        self.assertEqual(caught.exception.code, 130)

    @unittest.skipIf(sys.platform == 'win32',
                     'Windows reports a closed pipe as EINVAL, not EPIPE')
    def test_closed_stdout_pipe(self):
        # e.g. `jsonpointer /a big.json | head -c1`: the reader exits early
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='1')
            env.pop('PYTHONUNBUFFERED', None)
            proc = subprocess.run([sys.executable, self.SCRIPT, '/a', 'a.json'],
                                  cwd=self.dir, env=env, stdout=write_fd,
                                  stderr=subprocess.PIPE, encoding='utf-8')
        finally:
            os.close(write_fd)
        self.assertEqual(proc.stderr, '')
        self.assertEqual(proc.returncode, 141)

    def _run_closed_pipe(self, *args):
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='1')
            env.pop('PYTHONUNBUFFERED', None)
            return subprocess.run([sys.executable, self.SCRIPT] + list(args),
                                  cwd=self.dir, env=env, stdout=write_fd,
                                  stderr=subprocess.PIPE, encoding='utf-8')
        finally:
            os.close(write_fd)

    @unittest.skipIf(sys.platform == 'win32',
                     'Windows reports a closed pipe as EINVAL, not EPIPE')
    def test_closed_stdout_pipe_usage_error(self):
        # A usage error for a later file keeps its status and message after
        # output for an earlier file could not be written
        proc = self._run_closed_pipe('/a', 'a.json', 'missing.json')
        self.assertIn("can't open 'missing.json'", proc.stderr)
        self.assertNotIn('BrokenPipeError', proc.stderr)
        self.assertEqual(proc.returncode, 2)

    @unittest.skipIf(sys.platform == 'win32',
                     'Windows reports a closed pipe as EINVAL, not EPIPE')
    def test_closed_stdout_pipe_invalid_json(self):
        self._write('bad.json', '{"a": }')
        proc = self._run_closed_pipe('/a', 'a.json', 'bad.json')
        self.assertIn('JSONDecodeError', proc.stderr)
        self.assertNotIn('BrokenPipeError', proc.stderr)
        self.assertEqual(proc.returncode, 1)

    @unittest.skipIf(sys.platform == 'win32',
                     'Windows reports a closed pipe as EINVAL, not EPIPE')
    def test_closed_stdout_pipe_help(self):
        proc = self._run_closed_pipe('--help')
        self.assertEqual(proc.stderr, '')
        self.assertEqual(proc.returncode, 141)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'Needs /dev/full')
    def test_full_stdout(self):
        # Other write errors are reported by the interpreter as before,
        # without an additional traceback
        env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='1')
        env.pop('PYTHONUNBUFFERED', None)
        with open('/dev/full', 'w') as full:
            proc = subprocess.run([sys.executable, self.SCRIPT, '/a', 'a.json'],
                                  cwd=self.dir, env=env, stdout=full,
                                  stderr=subprocess.PIPE, encoding='utf-8')
        self.assertIn('No space left on device', proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)
        self.assertEqual(proc.returncode, 120)

    @unittest.skipIf(sys.platform == 'win32',
                     'Windows reports a closed pipe as EINVAL, not EPIPE')
    def test_closed_stderr_pipe(self):
        # A closed stderr is not a closed stdout: results are still written
        self._write('one.json', '{"a": 1}')
        self._write('none.json', '{"b": 1}')
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='1')
            env.pop('PYTHONUNBUFFERED', None)
            proc = subprocess.run([sys.executable, self.SCRIPT, '/a',
                                   'one.json', 'none.json', 'one.json'],
                                  cwd=self.dir, env=env, stdout=subprocess.PIPE,
                                  stderr=write_fd, encoding='utf-8')
        finally:
            os.close(write_fd)
        self.assertEqual(proc.stdout, '1\n1\n')
        self.assertEqual(proc.returncode, 1)

    @unittest.skipIf(sys.platform == 'win32', 'Needs os.close() in the child')
    def test_closed_stdout(self):
        # e.g. `jsonpointer /a a.json >&-`: sys.stdout is None
        env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='1')
        proc = subprocess.run([sys.executable, self.SCRIPT, '/a', 'a.json'],
                              cwd=self.dir, env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, encoding='utf-8',
                              preexec_fn=lambda: os.close(1))
        self.assertEqual(proc.stderr, '')
        self.assertEqual(proc.returncode, 0)

    def test_utf8_json_file_without_utf8_mode(self):
        self._write('unicode.json', '{"value": "🚀"}')
        proc = self._run('/value', 'unicode.json', utf8=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), '🚀')
        self.assertEqual(proc.stderr, '')

    def test_utf8_pointer_file_without_utf8_mode(self):
        self._write('unicode.json', json.dumps({'ä': 'expected'}))
        self._write('unicode.txt', '/ä\n')
        proc = self._run('-f', 'unicode.txt', 'unicode.json', utf8=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), 'expected')
        self.assertEqual(proc.stderr, '')

    def test_utf8_piped_input_with_legacy_stdio_encoding(self):
        self._write('unicode.json', json.dumps({'ä': 'expected', 'Ã¤': 'wrong'}))
        env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='0',
                   PYTHONIOENCODING='cp1252')
        for args, stdin in ((['/ä', '-'], '{"ä": "expected"}'),
                            (['-f', '-', 'unicode.json'], '/ä\n')):
            with self.subTest(args=args):
                proc = subprocess.run([sys.executable, self.SCRIPT] + args,
                                      cwd=self.dir, env=env, capture_output=True,
                                      input=stdin.encode('utf-8'))
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout), 'expected')
                self.assertEqual(proc.stderr, b'')

    def test_positional_pointer(self):
        proc = self._run('/a', 'a.json', 'b.json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, self.A_OUT + self.B_OUT)

    def test_positional_pointer_single_file(self):
        proc = self._run('/a', 'a.json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, self.A_OUT)

    def test_pointer_file(self):
        proc = self._run('-f', 'ptr.txt', 'a.json', 'b.json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, self.A_OUT + self.B_OUT)

    # 2026-10-11: A pointer file's trailing spaces are part of its member name.
    def test_pointer_file_preserves_member_whitespace(self):
        self._write('space.json', '{"a ": "expected", "a": "wrong"}')
        for newline in ('', '\n', '\r\n'):
            with self.subTest(newline=newline):
                with open(os.path.join(self.dir, 'space.txt'), 'w', newline='') as f:
                    f.write('/a ' + newline)
                proc = self._run('-f', 'space.txt', 'space.json')
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout, '"expected"\n')

    def test_pointer_file_single_file(self):
        proc = self._run('-f', 'ptr.txt', 'a.json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, self.A_OUT)

    def test_pointer_option(self):
        proc = self._run('-p', '/a', 'a.json', 'b.json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, self.A_OUT + self.B_OUT)

    def test_no_pointer(self):
        proc = self._run('a.json')
        self.assertEqual(proc.returncode, 2)
        self.assertIn('a JSON pointer is required', proc.stderr)

    def test_missing_pointer_multiple_files(self):
        proc = self._run('a.json', 'b.json')
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid JSON pointer 'a.json'", proc.stderr)
        self.assertEqual(proc.stdout, '')

    def test_invalid_pointer_file(self):
        self._write('bad.txt', 'a\n')
        proc = self._run('-f', 'bad.txt', 'a.json')
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid JSON pointer 'a'", proc.stderr)

    def test_invalid_pointer_file_encoding(self):
        with open(os.path.join(self.dir, 'bad.txt'), 'wb') as f:
            f.write(b'/\xff')
        for options in ([], ['--continue-on-error']):
            with self.subTest(options=options):
                proc = self._run(*options, '-f', 'bad.txt',
                                 'a.json', 'b.json')
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(proc.stdout, '')
                self.assertIn('could not decode pointer file:', proc.stderr)
                self.assertIn('decode', proc.stderr)
                self.assertNotIn('Traceback', proc.stderr)

    def test_empty_pointer(self):
        proc = self._run('', 'a.json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, '{"a": [1, 2, 3]}\n')

    def test_unresolvable_pointer(self):
        proc = self._run('/x', 'a.json')
        self.assertEqual(proc.returncode, 1)
        self.assertIn('Could not resolve pointer', proc.stderr)
        self.assertEqual(proc.stdout, '')

    def test_end_of_list_pointer(self):
        for content, pointer in (('[]', '/-'), ('[1, 2]', '/-'),
                                 ('{"a": []}', '/a/-')):
            with self.subTest(content=content, pointer=pointer):
                self._write('array.json', content)
                proc = self._run(pointer, 'array.json')
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, '')
                self.assertIn('Could not resolve pointer:', proc.stderr)
                self.assertNotIn('Traceback', proc.stderr)

    def test_end_of_list_pointer_in_one_file(self):
        self._write('array.json', '{"a": []}')
        self._write('member.json', '{"a": {"-": "value"}}')
        for files in (('array.json', 'member.json'),
                      ('member.json', 'array.json')):
            with self.subTest(files=files):
                proc = self._run('/a/-', *files)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, '"value"\n')
                self.assertIn('Could not resolve pointer:', proc.stderr)
                self.assertNotIn('Traceback', proc.stderr)

    def test_hyphen_object_member(self):
        self._write('member.json', '{"-": [1, 2]}')
        proc = self._run('/-', 'member.json')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, '[1, 2]\n')
        self.assertEqual(proc.stderr, '')

    def test_unresolvable_pointer_in_one_file(self):
        # /b resolves in b.json only; a.json is still reported but b.json
        # is processed
        proc = self._run('/b', 'a.json', 'b.json')
        self.assertEqual(proc.returncode, 1)
        self.assertIn('Could not resolve pointer', proc.stderr)
        self.assertEqual(proc.stdout, '1\n')

    def test_invalid_json(self):
        for content in ('', '{"a": }', '{"a": 1}\n{"a": 2}'):
            with self.subTest(content=content):
                self._write('invalid.json', content)
                proc = self._run('--continue-on-error', '/a', 'invalid.json')
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, '')
                self.assertIn("Could not parse JSON in 'invalid.json':",
                              proc.stderr)
                self.assertIn('line ', proc.stderr)
                self.assertNotIn('Traceback', proc.stderr)

    def test_invalid_json_in_one_file(self):
        self._write('invalid.json', '{"a": }')
        for index in range(3):
            with self.subTest(index=index):
                files = ['a.json', 'b.json']
                files.insert(index, 'invalid.json')
                proc = self._run('--continue-on-error', '/a', *files)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, self.A_OUT + self.B_OUT)
                self.assertIn("Could not parse JSON in 'invalid.json':",
                              proc.stderr)
                self.assertNotIn('Traceback', proc.stderr)

    def test_invalid_json_and_unresolvable_pointer(self):
        self._write('invalid.json', '{"a": }')
        proc = self._run('--continue-on-error', '/b',
                         'invalid.json', 'a.json', 'b.json')
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, '1\n')
        self.assertIn("Could not parse JSON in 'invalid.json':", proc.stderr)
        self.assertIn('Could not resolve pointer:', proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)

    def test_invalid_json_stops_without_continue_on_error(self):
        self._write('invalid.json', '{"a": }')
        for index in range(3):
            with self.subTest(index=index):
                files = ['a.json', 'b.json']
                files.insert(index, 'invalid.json')
                proc = self._run('/a', *files)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout,
                                 ''.join([self.A_OUT, self.B_OUT][:index]))
                self.assertIn('JSONDecodeError', proc.stderr)

    def test_invalid_encoding_in_one_file(self):
        with open(os.path.join(self.dir, 'invalid.json'), 'wb') as f:
            f.write(b'{"a":"\xff"}')
        for index in range(3):
            with self.subTest(index=index):
                files = ['a.json', 'b.json']
                files.insert(index, 'invalid.json')
                proc = self._run('--continue-on-error', '/a', *files)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, self.A_OUT + self.B_OUT)
                self.assertIn("Could not parse JSON in 'invalid.json':",
                              proc.stderr)
                self.assertIn('decode', proc.stderr)
                self.assertNotIn('Traceback', proc.stderr)

    def test_invalid_encoding_stops_without_continue_on_error(self):
        with open(os.path.join(self.dir, 'invalid.json'), 'wb') as f:
            f.write(b'{"a":"\xff"}')
        proc = self._run('/a', 'a.json', 'invalid.json', 'b.json')
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, self.A_OUT)
        self.assertIn('UnicodeDecodeError', proc.stderr)

    def test_continue_on_error_with_valid_files(self):
        for pointer in (['/a'], ['-p', '/a'], ['-f', 'ptr.txt']):
            with self.subTest(pointer=pointer):
                proc = self._run('--continue-on-error', *pointer,
                                 'a.json', 'b.json')
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout, self.A_OUT + self.B_OUT)
                self.assertEqual(proc.stderr, '')

    def test_continue_on_error_does_not_skip_missing_files(self):
        proc = self._run('--continue-on-error', '/a',
                         'a.json', 'missing.json', 'b.json')
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, self.A_OUT)
        self.assertIn('missing.json', proc.stderr)

    def test_missing_pointer_file(self):
        proc = self._run('-f', 'missing.txt', 'a.json')
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, '')
        self.assertIn("can't open 'missing.txt'", proc.stderr)

    def test_pointer_file_requires_value(self):
        proc = self._run('-f', '-p', '/a', 'a.json')
        self.assertEqual(proc.returncode, 2)
        self.assertIn('expected one argument', proc.stderr)

    def test_pointer_and_pointer_file_exclusive(self):
        proc = self._run('-p', '/a', '-f', 'ptr.txt', 'a.json')
        self.assertEqual(proc.returncode, 2)
        self.assertIn('not allowed with', proc.stderr)


class VerboseExceptionsTests(unittest.TestCase):

    def setUp(self):
        # Save original value and ensure verbose mode is on for each test
        self._original = jsonpointer.VERBOSE_EXCEPTIONS
        jsonpointer.VERBOSE_EXCEPTIONS = True

    def tearDown(self):
        jsonpointer.VERBOSE_EXCEPTIONS = self._original

    def test_verbose_exception_includes_doc(self):
        doc = {'foo': 1}
        try:
            resolve_pointer(doc, '/bar')
            self.fail('Expected JsonPointerException')
        except JsonPointerException as e:
            self.assertIn(repr(doc), str(e))

    def test_non_verbose_exception_excludes_doc(self):
        doc = {'foo': 1}
        jsonpointer.VERBOSE_EXCEPTIONS = False
        try:
            resolve_pointer(doc, '/bar')
            self.fail('Expected JsonPointerException')
        except JsonPointerException as e:
            self.assertNotIn(repr(doc), str(e))
            self.assertIn('bar', str(e))


class DocExampleTests(unittest.TestCase):
    """ Runs the shell examples from the documentation """

    ROOT = os.path.dirname(os.path.abspath(__file__))
    SCRIPT = os.path.join(ROOT, 'bin', 'jsonpointer')

    def _examples(self, name):
        """ Yields (command, expected output) pairs of the shell sessions in
        the ``code-block:: bash`` directives of the given doc file """
        with open(os.path.join(self.ROOT, 'doc', name), encoding='utf-8') as f:
            blocks = f.read().split('.. code-block:: bash\n')[1:]
        self.assertTrue(blocks, 'no bash examples found in ' + name)

        for block in blocks:
            # The block ends at the first non-indented line
            lines = []
            for line in block.splitlines()[1:]:
                if line and not line[0].isspace():
                    break
                lines.append(line)
            lines = textwrap.dedent('\n'.join(lines)).splitlines()

            cmd, output = None, []
            for line in lines + ['']:
                is_output = line.strip() and not line.startswith(('$ ', '#'))
                if cmd is not None and is_output:
                    output.append(line)
                    continue
                if cmd is not None:
                    yield cmd, ''.join(out + '\n' for out in output)
                cmd, output = None, []
                if line.startswith('$ '):
                    cmd = line[2:]

    def test_commandline_examples(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        env = dict(os.environ, PYTHONPATH=self.ROOT, PYTHONUTF8='1')

        examples = list(self._examples('commandline.rst'))
        self.assertTrue(any(cmd.startswith('jsonpointer ')
                            for cmd, _ in examples))
        for cmd, expected in examples:
            with self.subTest(cmd=cmd):
                args = shlex.split(cmd)
                if args[0] == 'cat':
                    # "cat" shows the input files used by later examples
                    path = os.path.join(tmpdir.name, args[1])
                    with open(path, 'w', encoding='utf-8') as f:
                        f.write(expected)
                    continue

                self.assertEqual(args[0], 'jsonpointer')
                result = subprocess.run([sys.executable, self.SCRIPT] + args[1:],
                                        cwd=tmpdir.name, env=env,
                                        capture_output=True, encoding='utf-8')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)


def load_tests(loader, tests, ignore):
    tests.addTests(doctest.DocTestSuite(jsonpointer))
    tests.addTests(doctest.DocFileSuite('doc/tutorial.rst'))
    return tests
