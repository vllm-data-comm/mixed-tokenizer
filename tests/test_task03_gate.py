"""Known-defect admission tests using the actual native semantic optimizer."""

from __future__ import annotations

import copy
import json
import unittest

from mixed_tokenizer.grammar_gate import semantic_gate
from xgrammar.testing import _get_masked_tokens_from_bitmask


class SemanticGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import xgrammar as xgr

        cls.xgr = xgr
        cls.compiler = xgr.GrammarCompiler(
            xgr.TokenizerInfo(
                [bytes([i]) for i in range(256)] + [b"<eos>"], stop_token_ids=[256]
            ),
            max_threads=1,
            cache_enabled=False,
        )

    def optimized(self, source, *, regex=False):
        grammar = (
            self.xgr.Grammar.from_regex(source)
            if regex
            else self.xgr.Grammar.from_ebnf(source)
        )
        package = json.loads(self.compiler.prepare_byte_grammar(grammar))
        return json.loads(package["grammar_json"])

    def test_f12_unicode_literal_cycle_is_allowed(self):
        semantic_gate(self.optimized("(é|中|😀)+!", regex=True))

    def test_f13_and_structural_variants_are_rejected(self):
        cases = {
            "original": 'root ::= r [乡-乢] "x"\nr ::= "b" r | "b"',
            "renamed": 'root ::= prefix [乡-乢] "x"\nprefix ::= "b" prefix | "b"',
            "split_tail": 'root ::= r [乡-乢] "x" "y"\nr ::= "b" r | "b"',
            "hex_class": r'root ::= r [\u4e61-\u4e62] "x"' + '\nr ::= "b" r | "b"',
            "tail_rule": 'root ::= r tail\nr ::= "b" r | "b"\ntail ::= [乡-乢] "x"',
        }
        for name, source in cases.items():
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "F13"):
                semantic_gate(self.optimized(source))

    def test_f14_and_structural_variants_are_allowed_after_trie_fix(self):
        cases = {
            "original": r'root ::= "\r\r\n"',
            "split_literal": r'root ::= "\r" "\r" "\n"',
            "class_spelling": r"root ::= [\r] [\r] [\n]",
            "named_rules": r"root ::= carriage carriage newline"
            + "\n"
            + r'carriage ::= "\r"'
            + "\n"
            + r'newline ::= "\n"',
            "nullable_middle": r'root ::= "\r" gap "\r\n"' + '\ngap ::= "x" | ""',
            "nullable_chain": r'root ::= "\r" gap "\r\n"'
            + '\ngap ::= other\nother ::= ""',
            "bounded_repeat": r'root ::= "\r"{2} "\n"',
            "unbounded_repeat": r'root ::= "\r"+ "\n"',
            "surrounded": r'root ::= "prefix" "\r\r\n" "suffix"',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                semantic_gate(self.optimized(source))

    def test_default_whitespace_requests_are_allowed(self):
        object_schema = {
            "type": "object",
            "properties": {
                "city": {"type": "string"},
                "population_millions": {"type": "number"},
            },
            "required": ["city", "population_millions"],
            "additionalProperties": False,
        }
        property_names_schema = {
            "type": "object",
            "propertyNames": {"pattern": "^[a-z_]+$"},
            "additionalProperties": {"type": "integer"},
        }
        structural_tag = {
            "type": "structural_tag",
            "format": {
                "type": "json_schema",
                "json_schema": object_schema,
                "any_order": True,
            },
        }
        grammars = (
            self.xgr.Grammar.from_json_schema(object_schema),
            self.xgr.Grammar.from_json_schema(property_names_schema),
            self.xgr.Grammar.from_structural_tag(structural_tag),
        )
        for grammar in grammars:
            with self.subTest(grammar=grammar):
                package = json.loads(self.compiler.prepare_byte_grammar(grammar))
                optimized = json.loads(package["grammar_json"])
                semantic_gate(optimized)
                compiled = self.compiler.compile_optimized_byte_grammar(
                    self.xgr.Grammar.deserialize_json(package["grammar_json"]),
                    package["plan_json"],
                )
                matcher = self.xgr.GrammarMatcher(compiled)
                bitmask = self.xgr.allocate_token_bitmask(1, 257)
                matcher.fill_next_token_bitmask(bitmask)

    def test_f14_mask_matches_accept_for_native_and_mixed_matchers(self):
        from fixtures import swap_table
        from test_task03_grammar import compile_pair

        from mixed_tokenizer.permutation import BytePermutation

        tokenizer = self.xgr.TokenizerInfo(
            [b"\r", b"\r\n", b"\r\r\n", b"</s>"], stop_token_ids=[3]
        )
        pair = compile_pair(
            self.xgr.Grammar.from_ebnf(r'root ::= "\r\r\n"'),
            tokenizer,
            BytePermutation(swap_table(0x0A, 0x0D)),
            inspect=False,
        )
        for name, compiled in (("native", pair.native), ("mixed", pair.mixed)):
            with self.subTest(name=name):
                matcher = self.xgr.GrammarMatcher(
                    compiled, terminate_without_stop_token=True
                )
                bitmask = self.xgr.allocate_token_bitmask(1, tokenizer.vocab_size)
                matcher.fill_next_token_bitmask(bitmask)
                self.assertEqual(
                    _get_masked_tokens_from_bitmask(bitmask, tokenizer.vocab_size),
                    [1, 3],
                )
                self.assertTrue(matcher.accept_token(2))
                self.assertTrue(matcher.is_terminated())

    def test_regular_constraints_without_known_conflicts_are_allowed(self):
        cases = {
            "empty": 'root ::= ""',
            "finite_enum": 'root ::= "read_file" | "edit_file"',
            "cr": r'root ::= "\r"',
            "lf": r'root ::= "\n"',
            "crlf": r'root ::= "\r\n"',
            "lfcrlf": r'root ::= "\n\r\n"',
            "branch_not_concatenation": r'root ::= "\r\r" | "\n"',
            "nonnullable_middle": r'root ::= "\r" gap "\r\n"' + '\ngap ::= "x"',
            "one_repeat": r'root ::= "\r"{0,1} "\n"',
            "zero_repeat": r'root ::= "\r"{0} "\r\n"',
            "zero_width_choices": r'root ::= "\r" gap "\n"' + '\ngap ::= "" | ""',
            "ascii_lookahead": 'root ::= r [a-c] "x"\nr ::= "b" r | "b"',
            "unicode_without_lookahead": 'root ::= [乡-乢] "x"',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                semantic_gate(self.optimized(source))

    def test_input_is_unchanged(self):
        grammar = self.optimized('root ::= "a" [b-z]*')
        before = copy.deepcopy(grammar)
        semantic_gate(grammar)
        self.assertEqual(before, grammar)

    def test_unoptimized_and_wrong_versions_are_rejected(self):
        grammar = self.optimized('root ::= "a"')
        grammar["optimized"] = False
        with self.assertRaisesRegex(ValueError, "optimized"):
            semantic_gate(grammar)
        grammar["optimized"] = True
        grammar["__VERSION__"] = "other"
        with self.assertRaisesRegex(ValueError, "v16"):
            semantic_gate(grammar)


if __name__ == "__main__":
    unittest.main()
