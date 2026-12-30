"""Structured native preparation must equal every legacy JSON value."""
from __future__ import annotations

import copy
import gc
import json
import unittest

import xgrammar as xgr


class StructuredBytePreparationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.info = xgr.TokenizerInfo(
            [bytes([i]) for i in range(256)]
            + [b'<eos>', b'ab', b'ac', b'abc', b'ba', b'bb', b'"', b'",'],
            stop_token_ids=[256],
        )
        cls.compiler = xgr.GrammarCompiler(cls.info, max_threads=1, cache_enabled=False)

    def assert_legacy_equivalent(self, source, *, experimental=False):
        grammar = xgr.Grammar.from_ebnf(source)
        legacy = json.loads(self.compiler.prepare_byte_grammar(
            grammar, experimental_unproven=experimental
        ))
        structured = self.compiler.prepare_byte_grammar_value(
            grammar, experimental_unproven=experimental
        )
        expected = {
            'grammar': json.loads(legacy['grammar_json']),
            'plan': json.loads(legacy['plan_json']),
        }
        self.assertEqual(structured, expected)
        self.assertEqual(set(structured), {'grammar', 'plan'})
        self.assertIsInstance(structured['grammar'], dict)
        self.assertIsInstance(structured['plan'], dict)
        # Both values must remain valid inputs to the unchanged native compile API.
        compiled = self.compiler.compile_optimized_byte_grammar(
            xgr.Grammar.deserialize_json(json.dumps(structured['grammar'])),
            json.dumps(structured['plan']),
            experimental_unproven=experimental,
        )
        self.assertGreater(compiled.memory_size_bytes, 0)
        return structured

    def test_simple_and_non_tail_sidecars_match(self):
        simple = self.assert_legacy_equivalent('root ::= "a" [b-z]*')
        self.assertNotIn('rule_calls', simple['plan'])
        self.assertNotIn('stack_observers', simple['plan'])
        recursive = self.assert_legacy_equivalent(
            'root ::= expr\nexpr ::= "call(" expr ")" | "ok"'
        )
        self.assertIn('rule_calls', recursive['plan'])
        self.assertIn('stack_observers', recursive['plan'])

    def test_json_schema_and_experimental_flag_match(self):
        grammar = xgr.Grammar.from_json_schema(
            '{"type":"object","properties":{"answer":{"const":"a"}},'
            '"required":["answer"],"additionalProperties":false}'
        )
        legacy = json.loads(self.compiler.prepare_byte_grammar(grammar))
        structured = self.compiler.prepare_byte_grammar_value(grammar)
        self.assertEqual(structured, {
            'grammar': json.loads(legacy['grammar_json']),
            'plan': json.loads(legacy['plan_json']),
        })
        experimental_grammar = xgr.Grammar.from_regex('[\\u4e61-\\u4e62]+')
        legacy = json.loads(self.compiler.prepare_byte_grammar(
            experimental_grammar, experimental_unproven=True
        ))
        structured = self.compiler.prepare_byte_grammar_value(
            experimental_grammar, experimental_unproven=True
        )
        self.assertEqual(structured, {
            'grammar': json.loads(legacy['grammar_json']),
            'plan': json.loads(legacy['plan_json']),
        })

    def test_deferred_observers_compile_without_serialized_lookahead_nodes(self):
        grammar = xgr.Grammar.from_json_schema(
            '{"type":"object","properties":{"city":{"type":"string"},'
            '"population_millions":{"type":"number"}},'
            '"required":["city","population_millions"],"additionalProperties":false}'
        )
        eager = json.loads(self.compiler.prepare_byte_grammar(grammar))
        deferred = json.loads(self.compiler.prepare_byte_grammar(
            grammar, defer_observers=True
        ))
        structured = self.compiler.prepare_byte_grammar_value(
            grammar, defer_observers=True
        )
        self.assertEqual(structured, {
            'grammar': json.loads(deferred['grammar_json']),
            'plan': json.loads(deferred['plan_json']),
        })
        eager_plan = json.loads(eager['plan_json'])
        self.assertTrue(eager_plan['observers'])
        deferred_plan = json.loads(deferred['plan_json'])
        self.assertEqual(deferred_plan['observers'], [])
        self.assertTrue(deferred_plan['lookahead_fsms'])
        self.assertEqual(deferred_plan['observer_node_limit'], 2000000)
        self.assertEqual(deferred['grammar_json'], eager['grammar_json'])
        from mixed_tokenizer.grammar_runtime import _validate_plan_fields
        self.assertEqual(
            _validate_plan_fields(deferred_plan, structured['grammar']), deferred_plan
        )
        eager_compiled = self.compiler.compile_optimized_byte_grammar(
            xgr.Grammar.deserialize_json(eager['grammar_json']), eager['plan_json']
        )
        deferred_grammar = xgr.Grammar.deserialize_json(deferred['grammar_json'])
        deferred_compiled = self.compiler.compile_optimized_byte_grammar(
            deferred_grammar, deferred['plan_json']
        )
        self.assertEqual(
            deferred_compiled.serialize_json(), eager_compiled.serialize_json()
        )
        from mixed_tokenizer.codec import canonical_json
        from mixed_tokenizer.grammar_ir import (
            translate_compilation_plan,
            translate_optimized_grammar,
            translate_tokenizer_info,
        )
        from mixed_tokenizer.grammar_raw import translate_compilation_plan_raw
        from mixed_tokenizer.permutation import BytePermutation
        permutation = BytePermutation(bytes(value ^ 0x80 for value in range(256)))
        mixed_info = xgr.TokenizerInfo.deserialize_json(json.dumps(
            translate_tokenizer_info(json.loads(self.info.serialize_json()), permutation)
        ))
        mixed_compiler = xgr.GrammarCompiler(
            mixed_info, max_threads=1, cache_enabled=False
        )
        mixed_grammar = xgr.Grammar.deserialize_json(json.dumps(
            translate_optimized_grammar(json.loads(eager['grammar_json']), permutation)
        ))
        mixed_eager = mixed_compiler.compile_optimized_byte_grammar(
            mixed_grammar,
            json.dumps(translate_compilation_plan(eager_plan, permutation)),
        )
        translated_deferred = translate_compilation_plan(deferred_plan, permutation)
        self.assertEqual(
            translate_compilation_plan_raw(deferred['plan_json'], permutation).encode(),
            canonical_json(translated_deferred),
        )
        mixed_deferred = mixed_compiler.compile_optimized_byte_grammar(
            mixed_grammar,
            translate_compilation_plan_raw(deferred['plan_json'], permutation),
        )
        self.assertEqual(mixed_deferred.serialize_json(), mixed_eager.serialize_json())
        inspected = json.loads(self.compiler.inspect_compilation(
            deferred_grammar, deferred['plan_json']
        ))
        self.assertEqual(
            inspected['compiled_grammar_json'], eager_compiled.serialize_json()
        )

    def test_deferred_observer_validation_is_fail_closed_and_recoverable(self):
        grammar = xgr.Grammar.from_json_schema(
            '{"type":"object","properties":{"city":{"type":"string"},'
            '"population_millions":{"type":"number"}},'
            '"required":["city","population_millions"],"additionalProperties":false}'
        )
        deferred = json.loads(self.compiler.prepare_byte_grammar(
            grammar, defer_observers=True
        ))
        eager = json.loads(self.compiler.prepare_byte_grammar(grammar))
        deferred_grammar = xgr.Grammar.deserialize_json(deferred['grammar_json'])
        deferred_plan = json.loads(deferred['plan_json'])
        expected = self.compiler.compile_optimized_byte_grammar(
            deferred_grammar, deferred['plan_json']
        ).serialize_json()
        cases = []

        missing_fsm = copy.deepcopy(deferred_plan)
        missing_fsm.pop('lookahead_fsms')
        cases.append(missing_fsm)
        incomplete_fsm = copy.deepcopy(deferred_plan)
        incomplete_fsm['lookahead_fsms'] = []
        cases.append(incomplete_fsm)
        contaminated = copy.deepcopy(deferred_plan)
        contaminated['observers'] = json.loads(eager['plan_json'])['observers']
        cases.append(contaminated)
        empty_eager = json.loads(eager['plan_json'])
        empty_eager['observers'] = []
        cases.append(empty_eager)

        from types import SimpleNamespace
        from mixed_tokenizer.grammar_runtime import _validate_plan
        profile = SimpleNamespace(
            vocab_size=deferred_plan['vocab_size'],
            tokenizer_info_json=self.info.serialize_json(),
        )
        for case_index, bad_plan in enumerate(cases):
            with self.subTest(case=case_index, fields=sorted(bad_plan)):
                with self.assertRaises(ValueError):
                    _validate_plan(
                        bad_plan, json.loads(deferred['grammar_json']), profile
                    )
                with self.assertRaises(RuntimeError):
                    self.compiler.compile_optimized_byte_grammar(
                        deferred_grammar, json.dumps(bad_plan)
                    )
        recovered = self.compiler.compile_optimized_byte_grammar(
            deferred_grammar, deferred['plan_json']
        )
        self.assertEqual(recovered.serialize_json(), expected)

    def test_validation_and_cache_contract_are_preserved(self):
        grammar = xgr.Grammar.from_ebnf('root ::= "a"')
        with self.assertRaises(TypeError):
            self.compiler.prepare_byte_grammar_value(None)
        for value in (0, -1, 10000001, True, 1.5):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                self.compiler.prepare_byte_grammar_value(grammar, max_observer_nodes=value)
        with self.assertRaises(TypeError):
            self.compiler.prepare_byte_grammar_value(grammar, experimental_unproven=1)
        with self.assertRaises(TypeError):
            self.compiler.prepare_byte_grammar_value(grammar, defer_observers=1)
        cached = xgr.GrammarCompiler(self.info, max_threads=1, cache_enabled=True)
        with self.assertRaisesRegex(RuntimeError, 'cache_enabled=False'):
            cached.prepare_byte_grammar_value(grammar)
    def test_repeated_results_are_reclaimed(self):
        grammar = xgr.Grammar.from_ebnf('root ::= "a" [b-z]*')

        def prepare():
            value = self.compiler.prepare_byte_grammar_value(grammar)
            self.assertIsInstance(value, dict)

        prepare()
        gc.collect()
        before = len(gc.get_objects())
        for _ in range(20):
            prepare()
        gc.collect()
        # A leaked opaque PyObject would retain hundreds of tracked containers per call.
        self.assertLessEqual(len(gc.get_objects()) - before, 64)


if __name__ == '__main__':
    unittest.main()
