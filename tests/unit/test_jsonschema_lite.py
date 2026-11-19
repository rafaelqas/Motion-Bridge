import math
import unittest

import _paths  # noqa: F401
from motionbridge_core.jsonschema_lite import SchemaDefinitionError, Validator


class JsonSchemaLiteTests(unittest.TestCase):
    def test_types_and_bool_is_not_integer(self):
        v = Validator({"type": "integer"})
        self.assertTrue(v.is_valid(3))
        self.assertTrue(v.is_valid(3.0))
        self.assertFalse(v.is_valid(True))
        self.assertFalse(v.is_valid(3.5))
        self.assertFalse(Validator({"type": "number"}).is_valid(False))

    def test_non_finite_numbers_rejected(self):
        v = Validator({"type": "number"})
        issues = v.errors(math.nan)
        self.assertEqual(issues[0].keyword, "finite")
        self.assertFalse(v.is_valid(math.inf))

    def test_object_keywords_and_paths(self):
        v = Validator({
            "type": "object",
            "required": ["a"],
            "additionalProperties": False,
            "properties": {"a": {"type": "number", "minimum": 0, "maximum": 1}, "b": {"type": "string", "pattern": "^x"}},
        })
        issues = v.errors({"a": 2, "b": "y", "c": 1})
        paths = {(i.path, i.keyword) for i in issues}
        self.assertIn(("$.a", "maximum"), paths)
        self.assertIn(("$.b", "pattern"), paths)
        self.assertIn(("$.c", "additionalProperties"), paths)
        self.assertEqual(v.errors({})[0].path, "$.a")

    def test_prefix_items_and_items_false(self):
        v = Validator({"type": "array", "prefixItems": [{"type": "number"}, {"type": "string"}], "items": False})
        self.assertTrue(v.is_valid([1, "a"]))
        self.assertFalse(v.is_valid([1, "a", 3]))
        self.assertFalse(v.is_valid(["a", "a"]))

    def test_one_of_any_of_not_if_then(self):
        v = Validator({"oneOf": [{"type": "null"}, {"type": "string", "minLength": 1}]})
        self.assertTrue(v.is_valid(None))
        self.assertTrue(v.is_valid("x"))
        self.assertFalse(v.is_valid(""))
        cond = Validator({
            "type": "object",
            "if": {"properties": {"k": {"const": "a"}}, "required": ["k"]},
            "then": {"required": ["x"]},
            "else": {"not": {"required": ["x"]}},
        })
        self.assertTrue(cond.is_valid({"k": "a", "x": 1}))
        self.assertFalse(cond.is_valid({"k": "a"}))
        self.assertFalse(cond.is_valid({"k": "b", "x": 1}))

    def test_ref_property_names_unique_items(self):
        v = Validator({
            "$defs": {"id": {"type": "string", "pattern": "^[a-z]+$"}},
            "type": "object",
            "propertyNames": {"$ref": "#/$defs/id"},
            "additionalProperties": {"type": "array", "uniqueItems": True},
        })
        self.assertTrue(v.is_valid({"abc": [1, 2]}))
        self.assertFalse(v.is_valid({"ABC": [1]}))
        self.assertFalse(v.is_valid({"abc": [1, 1]}))

    def test_json_equality_in_enum(self):
        v = Validator({"enum": [1, -1]})
        self.assertTrue(v.is_valid(1.0))
        self.assertFalse(v.is_valid(True))

    def test_unknown_keyword_is_schema_error(self):
        with self.assertRaises(SchemaDefinitionError):
            Validator({"type": "string", "format": "email"})
        with self.assertRaises(SchemaDefinitionError):
            Validator({"$ref": "http://example.com/x"}).errors(1)


if __name__ == "__main__":
    unittest.main()
