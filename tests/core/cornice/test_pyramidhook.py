import unittest

from kinto.core.cornice.pyramidhook import _mungle_view_args


class PyramidHookMungleViewArgsTest(unittest.TestCase):
    def test_mungle_view_args_does_not_mutate_existing_custom_predicates_list(self):
        existing = lambda info, req: True  # noqa: E731
        added = lambda req: True  # noqa: E731
        original_list = [existing]
        args = {"custom_predicates": original_list}

        _mungle_view_args(args, [{"kind": "accept", "value": added}])

        self.assertEqual(original_list, [existing])
        self.assertEqual(len(args["custom_predicates"]), 2)
