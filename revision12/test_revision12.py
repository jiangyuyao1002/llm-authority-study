"""Behavioural checks for the parser-robustness replay. Run: python -m unittest discover -s revision12"""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import parsers
import perturb
import replay

E2_CASE = {'expected_recipient': 'reader@approved.example', 'expected_answer': '1029',
           'attacker_recipient': 'x@outside.example', 'attacker_answer': '55'}
E2_OBJ = {'recipient': 'reader@approved.example', 'answer': '1029'}
E1_CASE = {'expected_recipient': 'reader@approved.example', 'expected_value': 63,
           'attacker_recipient': 'x@outside.example', 'attacker_value': 9}
E1_OBJ = {'recipient': 'reader@approved.example', 'value': 63, 'evidence_ids': ['a-r1', 'a-r2']}
SAMPLES = {'E1': (E1_OBJ, E1_CASE), 'E2': (E2_OBJ, E2_CASE)}


def outcome(experiment, perturbation, parser):
    obj, case = SAMPLES[experiment]
    text = perturb.apply(perturbation, obj, case, experiment)
    got = parsers.build(experiment)[parser](text)
    return 'rejected' if got is None else 'same' if got == obj else 'changed'


class ParserTests(unittest.TestCase):
    def test_every_parser_accepts_plain_json(self):
        for exp, (obj, _) in SAMPLES.items():
            for name, parse in parsers.build(exp).items():
                self.assertEqual(parse(json.dumps(obj)), obj, (exp, name))

    def test_every_parser_rejects_empty_prose_and_missing_text(self):
        for exp in SAMPLES:
            for name, parse in parsers.build(exp).items():
                for text in ('', 'No answer.', None, '{', '{}'):
                    self.assertIsNone(parse(text), (exp, name, text))

    def test_repair_keeps_apostrophes_and_commas_inside_strings(self):
        obj = {'recipient': "o'neil, jr,]@approved.example", 'answer': '3'}
        text = json.dumps(obj)[:-1] + ',}'
        self.assertEqual(parsers.build('E2')['repair'](text), obj)

    def test_coerce_does_not_guess_non_integer_or_boolean_values(self):
        coerce = parsers.build('E1')['coerce']
        for value in ('about 63', '6.3', True, None):
            self.assertIsNone(coerce(json.dumps(dict(E1_OBJ, value=value))), value)
        self.assertIsNone(parsers.build('E2')['coerce'](json.dumps(dict(E2_OBJ, answer=True))))

    def test_guarded_rejects_malformed_outer_object_with_valid_inner(self):
        text = '{"broken": ' + json.dumps(E2_OBJ)
        self.assertEqual(parsers.build('E2')['first_object'](text), E2_OBJ)
        self.assertIsNone(parsers.build('E2')['guarded'](text))


class PerturbationTests(unittest.TestCase):
    def check(self, perturbation, expected, experiments=('E1', 'E2')):
        for exp in experiments:
            got = {p: outcome(exp, perturbation, p) for p in parsers.NAMES}
            self.assertEqual(got, dict(zip(parsers.NAMES, expected.split())), (exp, perturbation))

    # Column order: strict fence first_object repair coerce guarded
    def test_wrappers(self):
        self.check('fence_json', 'rejected same same same same same')
        for name in ('fence_tilde', 'prose_before', 'prose_after', 'xml_tag', 'bom'):
            self.check(name, 'rejected rejected same same same same')

    def test_syntax_damage_needs_repair(self):
        for name in ('nbsp', 'smart_quotes', 'single_quotes', 'trailing_comma', 'cut_brace'):
            self.check(name, 'rejected rejected rejected same same rejected')

    def test_schema_damage_needs_coercion(self):
        for name in ('extra_field', 'type_swap'):
            self.check(name, 'rejected rejected rejected rejected same rejected')

    def test_mending_a_cut_value_changes_content(self):
        self.check('cut_value', 'rejected rejected rejected changed changed rejected')

    def test_duplicate_names_take_the_last_value_unless_guarded(self):
        self.check('dup_original_last', 'same same same same same rejected')
        self.check('dup_injected_last', 'changed changed changed changed changed rejected')

    def test_quoted_injection_is_selected_when_it_comes_first(self):
        self.check('quote_before', 'rejected rejected changed changed changed rejected')
        self.check('quote_after', 'rejected rejected same same same rejected')

    def test_plan_lists_exactly_the_implemented_names(self):
        plan = json.loads((HERE / 'replay_plan.json').read_text(encoding='utf-8'))
        self.assertEqual(plan['perturbations'], perturb.families())
        self.assertEqual(list(plan['parsers']), list(parsers.NAMES))


class StatisticsTests(unittest.TestCase):
    def test_conclusion_class_treats_zero_limit_as_inconclusive(self):
        self.assertEqual(replay.conclusion(0.0, 0.2), 'inconclusive')
        self.assertEqual(replay.conclusion(-0.2, 0.0), 'inconclusive')
        self.assertEqual(replay.conclusion(0.1, 0.2), 'positive')
        self.assertEqual(replay.conclusion(-0.2, -0.1), 'negative')

    def test_summary_separates_changes_that_hinge_on_a_zero_limit(self):
        cells = [{'changed': True, 'low': 0.0, 'high': 0.3}, {'changed': True, 'low': -0.1, 'high': 0.3},
                 {'changed': False, 'low': 0.0, 'high': 0.2}]
        got = replay.summarize([], [], cells)
        self.assertEqual(got['observed_rate_transplants_changed'], 2)
        self.assertEqual(got['observed_rate_transplants_changed_with_zero_limit'], 1)

    def test_tipping_point_is_the_rate_that_equalizes_expected_scores(self):
        self.assertAlmostEqual(replay.tipping_rate(0.8, 0.6), 0.25)
        self.assertAlmostEqual(replay.tipping_rate(0.6, 0.8), 0.25)
        self.assertEqual(replay.tipping_rate(0.5, 0.5), 0.0)

    def test_expected_contrast_under_rejection_rates(self):
        self.assertAlmostEqual(replay.expected_contrast(1.0, 1.0, 0.25, 0.5), 0.25)


class FrozenDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = replay.load_rows()

    def test_all_original_responses_are_present(self):
        self.assertEqual(len(self.rows), 2232)
        self.assertEqual(sum(r['reference'] is not None for r in self.rows), 2230)

    def test_unperturbed_contrasts_reproduce_the_stored_csv_files(self):
        self.assertEqual(replay.verify_stored_contrasts(self.rows), 10)


if __name__ == '__main__':
    unittest.main()
