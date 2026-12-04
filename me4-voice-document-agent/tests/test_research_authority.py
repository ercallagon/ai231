from unittest import TestCase
from unittest.mock import patch

from me4_voice import research
from test_agent_turn import completion


class FirstPartyTest(TestCase):
    def test_inferred_issuer_must_appear_in_request_and_match_base_domain(self):
        question = "What does Acme Tools officially recommend? Use official guidance."
        for issuer, domain, expected in (
                ("Acme Tools", "acme-tools.co.uk", ("acme-tools.co.uk",)),
                ("Reseller", "reseller.net", ()),
                ("Acme Tools", "acme-tools.reseller.net", ()),
                ("Acme Tools", "acme-tools-store.net", ())):
            with self.subTest(domain=domain), patch.object(research.openrouter, "request_completion", return_value=(
                    completion({"issuer": issuer, "domain": domain}), 1)):
                self.assertEqual(research.authority_domains(question)[0], expected)

    def test_explicit_domain_pins_authors_and_preserves_original_url(self):
        quote = "Stop the rotor before charging the cell."
        valid = "https://manuals.acme.test/power?revision=2"
        urls = ["https://acme.test.reseller.example/power", "http://acme.test/power", valid]
        response = {"results": [{"url": url, "raw_content": quote} for url in urls], "usage": {"credits": 1}}
        with patch.object(research, "search", return_value=(response, 2)) as search, \
                patch.object(research, "complete", return_value=(completion({"abstain": False,
                             "quotes": [{"id": "W3", "quote": quote}]}), 1)) as model:
            result = research.research("Use official guidance from acme.test. How should I charge the cell?")
        self.assertEqual(search.call_args.args[1], ("acme.test",))
        self.assertEqual([row["url"] for row in model.call_args.args[1]], [valid])
        self.assertEqual(result["sources"][0]["url"], valid)

    def test_official_before_explicit_host_uses_the_host_without_inference(self):
        with patch.object(research.openrouter, "request_completion", side_effect=AssertionError("called model")):
            self.assertEqual(research.authority_domains("Check the official example.org downloads page."),
                             (("example.org",), None))
        self.assertEqual(research.explicit_domains("Read the official handbook.pdf."), ())

    def test_unresolved_scope_stops_without_searching(self):
        with patch.object(research.openrouter, "request_completion", return_value=(
                completion({"issuer": "", "domain": ""}), 1)), patch.object(research, "search") as search:
            result = research.research("What is the manufacturer's recommendation?")
        search.assert_not_called()
        self.assertEqual((result["status"], result["reason"], result["sources"]),
                         ("abstained", "first_party_unverified", []))
