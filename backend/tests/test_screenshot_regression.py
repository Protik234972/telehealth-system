import os
import sys
import unittest
from fastapi.testclient import TestClient

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import backend.main as main_module
from backend.ml.preprocess import preprocess_text
from backend.tests.test_app import FakeDB


# All 11 distinct clinical triage cases from the mentor screenshots
SCREENSHOT_CASES = [
    {
        "id": "SCR-01",
        "patient": "ron",
        "text": "[Duration: 3–7 Days] Changes in bowel habits, frequent urination, or urinary discomfort",
        "expected": "Routine",
    },
    {
        "id": "SCR-02",
        "patient": "wina",
        "text": "[Reported Symptoms: Allergic Reaction / Swelling | Duration: 1–2 Days] numb face",
        "expected": "Emergency",
    },
    {
        "id": "SCR-03",
        "patient": "amy",
        "text": "[Duration: 1–2 Days] sudden fever with headache, pain behind the eyes, muscle/joint/bone aches, nausea or vomiting, and rash.",
        "expected": "Urgent",
    },
    {
        "id": "SCR-04",
        "patient": "john",
        "text": "[Reported Symptoms: High Fever >38.5°C | Duration: 1–2 Days] a sudden high fever (up to 40°C / 104°F) along with severe aches, nausea, vomiting, or a rash",
        "expected": "Urgent",
    },
    {
        "id": "SCR-05",
        "patient": "Tashfiq",
        "text": "[Duration: 1–2 Days] a sudden high fever (up to 40°C / 104°F) along with severe aches, nausea, vomiting, or a rash",
        "expected": "Urgent",
    },
    {
        "id": "SCR-06",
        "patient": "Hamizah_vertigo",
        "text": "[Duration: 1–2 Days] vertigo few times",
        "expected": "Routine",
    },
    {
        "id": "SCR-07",
        "patient": "Hamizah_NV_SH",
        "text": "[Reported Symptoms: Nausea / Vomiting, Severe Headache | Duration: 1–2 Days] Patient presents with Nausea / Vomiting, Severe Headache experienced for 1–2 Days.",
        "expected": "Urgent",
    },
    {
        "id": "SCR-08",
        "patient": "Hamizah_SH_NV",
        "text": "[Reported Symptoms: Severe Headache, Nausea / Vomiting | Duration: < 2 Hours] Patient presents with Severe Headache, Nausea / Vomiting experienced for < 2 Hours.",
        "expected": "Urgent",
    },
    {
        "id": "SCR-09",
        "patient": "Hamizah_HF",
        "text": "[Reported Symptoms: High Fever >38.5°C | Duration: < 2 Hours] Patient presents with High Fever >38.5°C experienced for < 2 Hours.",
        "expected": "Urgent",
    },
    {
        "id": "SCR-10",
        "patient": "Hamizah_skull",
        "text": "[Duration: < 2 Hours] broken skull, severe bleeding",
        "expected": "Emergency",
    },
    {
        "id": "SCR-11",
        "patient": "New_Test",
        "text": "[Duration: < 2 Hours] Normal pain on leg, and headache",
        "expected": "Routine",
    },
]


class ScreenshotRegressionTests(unittest.TestCase):
    def setUp(self):
        self.fake_db = FakeDB()
        self.orig_db = main_module.db
        self.orig_smtp = (main_module.SMTP_EMAIL, main_module.SMTP_PASSWORD)
        main_module.db = self.fake_db
        main_module.SMTP_EMAIL = ""
        main_module.SMTP_PASSWORD = ""
        self.client = TestClient(main_module.app)

    def tearDown(self):
        main_module.db = self.orig_db
        main_module.SMTP_EMAIL, main_module.SMTP_PASSWORD = self.orig_smtp

    def _register_patient_headers(self, username="scr_patient"):
        res = self.client.post(
            "/register",
            json={
                "username": username,
                "password": "password123",
                "email": f"{username}@example.com",
                "mobile": "+60123456789",
                "role": "patient",
            },
        )
        self.assertEqual(res.status_code, 200)
        login_res = self.client.post(
            "/login",
            data={"username": username, "password": "password123"},
        )
        self.assertEqual(login_res.status_code, 200)
        return {"Authorization": f"Bearer {login_res.json()['access_token']}"}

    def test_all_11_screenshot_cases_hybrid_triage(self):
        for case in SCREENSHOT_CASES:
            with self.subTest(case=case["id"]):
                urgency, kws, source, conf = main_module.hybrid_clinical_triage(case["text"])
                self.assertEqual(
                    urgency,
                    case["expected"],
                    msg=f"{case['id']} ({case['patient']}) returned {urgency} via {source} ({kws})",
                )
                if case["expected"] == "Routine":
                    self.assertEqual(kws, [])
                else:
                    self.assertTrue(len(kws) >= 1)
                for kw in kws:
                    self.assertNotIn("_", kw, msg=f"{case['id']} leaked raw snake_case flag: {kw}")
                    self.assertTrue(kw[0].isupper(), msg=f"{case['id']} flag should be title/display text: {kw}")

        # Verify specific expected clinical flags for key screenshot cases
        _, wina_kws, _, _ = main_module.hybrid_clinical_triage(SCREENSHOT_CASES[1]["text"])
        self.assertIn("Facial Numbness (Neuro Red Flag)", wina_kws)
        self.assertIn("Anaphylaxis / Facial & Airway Swelling", wina_kws)

        for idx in (2, 3, 4):  # SCR-03, SCR-04, SCR-05 Dengue-like Urgent fever syndromes
            _, fever_kws, _, _ = main_module.hybrid_clinical_triage(SCREENSHOT_CASES[idx]["text"])
            self.assertIn("Acute Systemic Symptoms", fever_kws)
            self.assertTrue(any("High Fever" in k for k in fever_kws), msg=f"Missing High Fever flag in {fever_kws}")

    def test_pure_ml_probabilities_on_screenshot_cases(self):
        model = main_module.triage_model
        self.assertIsNotNone(model, "triage_model.pkl must be loaded")

        for case in SCREENSHOT_CASES:
            with self.subTest(case=case["id"]):
                processed = preprocess_text(case["text"])
                probs = model.predict_proba([processed])[0]
                prob_dict = {cls: float(p) for cls, p in zip(model.classes_, probs)}
                top_class = max(prob_dict, key=prob_dict.get)
                self.assertEqual(
                    top_class,
                    case["expected"],
                    msg=f"{case['id']} pure ML probs={prob_dict}, processed='{processed}'",
                )
                if case["expected"] == "Routine":
                    self.assertLess(
                        prob_dict["Emergency"],
                        0.35,
                        msg=f"{case['id']} Routine case exceeded Emergency threshold: {prob_dict}",
                    )

    def test_portal_checkbox_and_negation_edge_cases(self):
        # Current PatientPortal.jsx Emergency checkboxes
        for cb in ("Chest Pain / Pressure", "Shortness of Breath"):
            text = f"[Reported Symptoms: {cb} | Duration: < 2 Hours] Patient presents with {cb} experienced for < 2 Hours."
            urgency, kws, source, _ = main_module.hybrid_clinical_triage(text)
            self.assertEqual(urgency, "Emergency", msg=f"{cb} -> {urgency} ({source})")

        # Cough / Sore Throat alone -> Routine
        u1, _, _, _ = main_module.hybrid_clinical_triage(
            "[Reported Symptoms: Cough / Sore Throat | Duration: 1–2 Days] Patient presents with Cough / Sore Throat experienced for 1–2 Days."
        )
        self.assertEqual(u1, "Routine")

        # Cough / Sore Throat + acute red flags -> Urgent (must NOT hit Routine fast-path)
        u2, _, _, _ = main_module.hybrid_clinical_triage(
            "[Reported Symptoms: Cough / Sore Throat | Duration: 3–7 Days] Productive cough with rust-colored sputum and fever 102.8F"
        )
        self.assertEqual(u2, "Urgent")

        # Cough / Sore Throat + Urgent checkbox -> Urgent
        u3, _, _, _ = main_module.hybrid_clinical_triage(
            "[Reported Symptoms: Cough / Sore Throat, High Fever >38.5°C | Duration: 1–2 Days] Patient presents with Cough / Sore Throat, High Fever >38.5°C experienced for 1–2 Days."
        )
        self.assertEqual(u3, "Urgent")

        # Controlled bleeding remains Urgent; severe uncontrolled bleeding is Emergency
        u4, _, _, _ = main_module.hybrid_clinical_triage(
            "[Duration: < 2 Hours] Deep laceration on palm, bleeding controlled with direct pressure but gaping open"
        )
        self.assertEqual(u4, "Urgent")

        u5, _, _, _ = main_module.hybrid_clinical_triage(
            "[Duration: < 2 Hours] Severe bleeding from deep scalp laceration, will not stop"
        )
        self.assertEqual(u5, "Emergency")

        # Negation guards: Allergic Reaction checkbox + negated airway symptoms stays Urgent
        u6, _, _, _ = main_module.hybrid_clinical_triage(
            "[Reported Symptoms: Allergic Reaction / Swelling | Duration: 1–2 Days] Mild arm rash, no throat swelling, no wheezing, no numb face"
        )
        self.assertEqual(u6, "Urgent")

        u6b, _, _, _ = main_module.hybrid_clinical_triage(
            "[Reported Symptoms: Allergic Reaction / Swelling | Duration: < 2 Hours] no throat swelling, no wheezing"
        )
        self.assertEqual(u6b, "Urgent")

        # Negation guards on urgent febrile rules
        u7, _, _, _ = main_module.hybrid_clinical_triage(
            "[Duration: 1–2 Days] Mild cold, no sudden fever, no headache, no rash"
        )
        self.assertEqual(u7, "Routine")

        # Negated severe bleeding / skull fracture must NOT trigger Emergency
        for neg_text in (
            "no severe bleeding, no broken skull",
            "do not have severe bleeding or broken skull",
            "[Duration: < 2 Hours] no severe bleeding, no broken skull",
        ):
            u_neg, kws_neg, src_neg, _ = main_module.hybrid_clinical_triage(neg_text)
            self.assertNotEqual(
                u_neg,
                "Emergency",
                msg=f"Negated text falsely escalated to Emergency: {neg_text!r} -> {u_neg} ({src_neg}, {kws_neg})",
            )

        # Severe bleeding that has stopped / been controlled must route Urgent, not Emergency
        u_ctrl, _, _, _ = main_module.hybrid_clinical_triage(
            "[Duration: < 2 Hours] Severe bleeding initially, bleeding stopped with direct pressure"
        )
        self.assertEqual(u_ctrl, "Urgent")

        # Additional facial numbness phrasings -> Emergency
        for numb_text in ("face is numb", "numbness in the face"):
            u_numb, kws_numb, _, _ = main_module.hybrid_clinical_triage(numb_text)
            self.assertEqual(u_numb, "Emergency")
            self.assertIn("Facial Numbness (Neuro Red Flag)", kws_numb)

        # Allergic Reaction / Swelling + airway / lip swelling / fainting -> Emergency
        for airway_txt in (
            "[Reported Symptoms: Allergic Reaction / Swelling | Duration: < 2 Hours] lip swelling",
            "[Reported Symptoms: Allergic Reaction / Swelling | Duration: < 2 Hours] trouble swallowing and wheezing",
            "[Reported Symptoms: Allergic Reaction / Swelling | Duration: < 2 Hours] feeling dizzy and fainting",
        ):
            u_anaph, _, _, _ = main_module.hybrid_clinical_triage(airway_txt)
            self.assertEqual(u_anaph, "Emergency", msg=f"Expected Emergency for {airway_txt}")

        # Acute Injury / Bleeding: controlled/sprain stays Urgent; severe/skull/collapse -> Emergency
        u_inj_ctrl, _, _, _ = main_module.hybrid_clinical_triage(
            "[Reported Symptoms: Acute Injury / Bleeding | Duration: < 2 Hours] Deep cut on hand, bleeding controlled with towel"
        )
        self.assertEqual(u_inj_ctrl, "Urgent")
        for inj_emerg in (
            "[Reported Symptoms: Acute Injury / Bleeding | Duration: < 2 Hours] broken skull, severe bleeding",
            "[Reported Symptoms: Acute Injury / Bleeding | Duration: < 2 Hours] heavy bleeding and fainting",
        ):
            u_inj_e, _, _, _ = main_module.hybrid_clinical_triage(inj_emerg)
            self.assertEqual(u_inj_e, "Emergency", msg=f"Expected Emergency for {inj_emerg}")

        # Remaining PatientPortal.jsx Urgent checkboxes
        for cb in ("Dizziness / Fainting", "Abdominal Pain"):
            txt = f"[Reported Symptoms: {cb} | Duration: 1–2 Days] Patient presents with {cb} experienced for 1–2 Days."
            u_cb, kws_cb, _, _ = main_module.hybrid_clinical_triage(txt)
            self.assertEqual(u_cb, "Urgent")
            self.assertIn(cb, kws_cb)

        # Empty / whitespace / metadata-only inputs must NOT false-alarm as Emergency
        for empty_txt in ("", "   ", "[Duration: < 2 Hours]"):
            u_emp, kws_emp, _, _ = main_module.hybrid_clinical_triage(empty_txt)
            self.assertEqual(u_emp, "Routine", msg=f"Empty/metadata input {empty_txt!r} returned {u_emp}")
            self.assertEqual(kws_emp, [])

        # Mild Routine guards must NOT override red flags
        self.assertNotEqual(
            main_module.hybrid_clinical_triage(
                "[Duration: 1–2 Days] vertigo few times, with blurred vision and weakness"
            )[0],
            "Routine",
        )
        self.assertEqual(
            main_module.hybrid_clinical_triage(
                "[Duration: 3–7 Days] Changes in bowel habits, frequent urination, with fever and flank pain"
            )[0],
            "Urgent",
        )
        self.assertNotEqual(
            main_module.hybrid_clinical_triage(
                "[Duration: < 2 Hours] Normal pain on leg, and headache with fever and vomiting"
            )[0],
            "Routine",
        )

    def test_preprocess_strips_duration_metadata_only(self):
        proc1 = preprocess_text("[Duration: 1–2 Days] vertigo few times")
        self.assertNotIn("duration", proc1)
        self.assertNotIn("day", proc1)
        self.assertIn("vertigo", proc1)

        proc2 = preprocess_text(
            "[Reported Symptoms: High Fever >38.5°C | Duration: < 2 Hours] Patient presents with High Fever >38.5°C experienced for < 2 Hours."
        )
        self.assertNotIn("duration", proc2)
        self.assertNotIn("hour", proc2)
        self.assertIn("high", proc2)
        self.assertIn("fever", proc2)

    def test_submit_symptoms_api_end_to_end_screenshot_cases(self):
        headers = self._register_patient_headers("scr_e2e_user")

        for case in SCREENSHOT_CASES:
            with self.subTest(case=case["id"]):
                res = self.client.post(
                    "/submit-symptoms",
                    json={
                        "patient_name": case["patient"],
                        "contact_info": "patient@example.com",
                        "symptom_text": case["text"],
                    },
                    headers=headers,
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertEqual(body["urgency"], case["expected"])
                self.assertIn("appointment_details", body)
                self.assertEqual(body["appointment_details"]["ai_urgency_score"], case["expected"])
                for kw in body["appointment_details"].get("critical_keywords", []):
                    self.assertNotIn("_", kw, msg=f"{case['id']} API leaked raw snake_case flag: {kw}")
                    self.assertTrue(kw[0].isupper(), msg=f"{case['id']} API flag not human-readable: {kw}")

        # Negative safety case via /submit-symptoms
        neg_res = self.client.post(
            "/submit-symptoms",
            json={
                "patient_name": "Safety Negation",
                "contact_info": "patient@example.com",
                "symptom_text": "no severe bleeding, no broken skull",
            },
            headers=headers,
        )
        self.assertEqual(neg_res.status_code, 200)
        self.assertNotEqual(neg_res.json()["urgency"], "Emergency")

        # Short symptom_text (< 10 chars) rejected by FastAPI validation
        short_res = self.client.post(
            "/submit-symptoms",
            json={
                "patient_name": "Short Input",
                "contact_info": "patient@example.com",
                "symptom_text": "cough",
            },
            headers=headers,
        )
        self.assertEqual(short_res.status_code, 422)


if __name__ == "__main__":
    unittest.main(verbosity=2)
