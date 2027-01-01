"""QC: a job goes only when its description says outright that he must speak a language he doesn't. Goes into 找岗位/."""
import pytest

import gate


@pytest.mark.parametrize("line", [
    "Work with native Spanish speakers on our customer team", "Our clients speak fluent Spanish and we serve them daily", "You will support our bilingual Spanish call center",
    "Fluency in a second language (Spanish, French or German)", "Fluency in a language other than English, including Spanish", "Fluency in English and one of French, German or Spanish",
    "Fluency in Spanish required for Latin America offices", "Spanish proficiency optional", "Fluency in Spanish considered", "Proficient in SAP and working with our German colleagues",
    "Fluent English speaker, Korean-owned company", "Dutch Bros team members must be 18", "Polish resumes before sending, must be detail oriented", "German citizenship is required for the Berlin program",
    "Bachelor's in French, German, or International Business required", "Spanish speaking patients must be served with respect", "Business-level Japanese training is provided"])
def test_about_somebody_or_something_else(line):
    assert gate.must_speak(f"We are a growing firm. {line}. Pay is $25 an hour.") == ""


@pytest.mark.parametrize("jd, goes", [
    ("Required Qualifications • Strong writing. Preferred Qualifications • Fluency in Spanish. Work Environment", False),  # Disability Law Colorado
    ("Preferable qualifications but not required: * Spanish Language Fluency (Fluent or Native Speaker proficiency) * Photography", False),  # La Casita
    ("Nice to have: • Excel • Fluent in German • Travel", False),
    ("Preferred: • Excel. Required: • Fluent in German • Travel", True), ("Requirements • Degree • Bilingual in English and Spanish • Excel", True)])
def test_the_heading_above_it_counts(jd, goes):
    assert bool(gate.must_speak(jd)) == goes


@pytest.mark.parametrize("line", ["Must be fluent in Spanish", "Must speak fluent Portuguese", "Business-level Japanese is required", "Ability to read, write and speak Spanish required",
                                  "Good written and spoken German are required", "Native or near-native German", "Spanish is a must"])
def test_what_is_demanded_still_goes(line):
    assert gate.must_speak(f"We are a growing firm. {line}. Pay is $25 an hour.") == line
