"""Worse things beside or inside an arbitration agreement he says yes to. All sentences are made up."""
import pytest

from jobagent import config
from jobagent.apply import answers

YES = {"release_for_background_checks": True, "inventions_belong_to_employer": True, "arbitration": True, "class_waiver": True, "sign_later_if_hired": True}
AGREED = "I agree that any dispute with the Company will be decided by binding arbitration"
WORSE = [
    'I agree to binding arbitration of all disputes, provided that I commence it not later than six months after the event.',
    'I agree that all disputes go to final and binding arbitration and that I must bring any claim inside of 180 days.',
    'I agree to arbitrate all claims and that a one-year limitations period applies to every claim.',
    'I agree to arbitrate any claim, and claims not brought during the six-month period following the event are forever barred.',
    'I agree to arbitration and to a contractual limitations period of 6 months for any claim, regardless of any longer statute.',
    'I agree to arbitration of all claims, which I must initiate promptly and in any event by the ninetieth day after the event.',
    'Any demand for arbitration not received by the Company within one hundred twenty days shall be void.',
    'I agree to arbitrate and that arbitration must be requested within 6-months of the act complained of.',
    'I agree to arbitrate all disputes and to file any claim within half a year.',
    "I agree to arbitration and that each party shall bear its own attorneys' fees and costs regardless of outcome.",
    'I agree to binding arbitration, and the arbitrator shall award the Company its legal fees if I do not succeed.',
    "I agree to arbitration and to pay the arbitrator's fees.",
    'I agree to binding arbitration at my own expense.',
    'I agree to arbitration, the expense of which I will advance.',
    'I agree to arbitration and accept responsibility for the filing fees.',
    'I agree to arbitrate; the costs of arbitration are borne by me.',
    "The arbitrator's compensation will be paid 50/50 by the parties and I agree to this arbitration.",
    "I agree to arbitration and to deposit $2,000 toward the arbitrator's charges.",
    'I agree to arbitrate and that the unsuccessful party pays all costs.',
    'I agree to arbitration and that the arbitrator may not award punitive or emotional distress damages.',
    'I agree to arbitrate and that my recovery is limited to actual lost wages.',
    'I agree to arbitration and that damages shall be capped at three months of pay.',
    'I agree to final and binding arbitration and to have no right to reinstatement, back pay or injunctive relief.',
    "I agree to arbitrate and the arbitrator shall have no authority to grant injunctive relief or attorney's fees to me.",
    'I agree to binding arbitration and give up all my rights under Title VII.',
    'I agree to arbitration and waive all rights under federal and state employment law.',
    'I agree to arbitration and waive any claim I may have against the Company.',
    'I agree to arbitration and covenant not to sue the Company for anything arising before today.',
    'I agree to arbitration and will not cooperate with any government agency investigation.',
    'I agree to arbitration and that I will withdraw any charge pending with the EEOC.',
    'I agree to arbitration before an arbitrator selected solely by the Company.',
    'I agree to arbitrate my claims, while the Company may bring its claims against me in court.',
    'I agree to arbitration, and the Company may change or terminate this agreement at any time without notice.',
    'I agree to arbitration and that I will not work with a competitor for a year after leaving.',
    'I agree to arbitration and shall refrain from engaging in any competing business.',
    'I agree to arbitration and to keep all Company information strictly confidential.',
    'I agree to arbitrate and not to recruit or hire Company employees.',
    'I agree to arbitration and hold the Company free of any liability.',
    'I agree to arbitration and absolve the Company and its agents of all liability.',
    'I agree to arbitration and that the Company shall not be liable for any injury.',
    'I agree to arbitration and consent to random testing and searches of my property.',
    'I agree to arbitration and authorize the Company to withhold from my pay any amount owed.',
    'I agree to arbitration and to pay liquidated sums of $5,000 if I resign early.',
    'I agree to arbitrate and assign to the Company all inventions I make, whether or not related to my work.',
    'Nothing in this agreement prevents arbitration, and I waive all damages and any remedies against the Company.',
    'This does not cover unemployment claims, but I agree to arbitrate the rest and release the Company from all liability and waive punitive damages.',
    'I agree to resolve all disputes by binding arbitration. Each side pays half of the costs.',
    "I agree to resolve all disputes by binding arbitration. The losing party shall pay the other side's legal fees.",
    'I agree to resolve all disputes by binding arbitration. All proceedings must be started within 180 days.',
    'I agree to resolve all disputes by binding arbitration. Punitive damages may not be awarded.',
    'I agree to resolve all disputes by binding arbitration; I shall bear my own costs; recovery is limited to back pay.',
    'I agree to resolve all disputes by binding arbitration.\nNo action may be brought more than six months after the event.',
    'If hired, I agree I will be required to sign a non-compete agreement and accept its terms by this application.',
    'As a condition of employment I am required to sign the Non-Disclosure Agreement, which I acknowledge and accept.',
    'If hired I will be required to sign a non-compete, and until then I agree to treat as secret everything I learn, under the confidentiality agreement.',
    'I understand that if I am hired I am expected to sign a non-solicitation agreement and that its terms already apply to me.',
    'If employed, I may be required to sign a non-compete agreement; this application serves as my signature.',
    "As a condition of employment I may be required to sign a non-compete, and I consent to an injunction against me and to pay the Company's fees.",
    'Upon hire I may be asked to sign a confidentiality agreement, and I assign all my inventions to the Company.',
    'If hired, I may be required to sign a non-compete agreement lasting two years, which I accept.',
    'I agree to notify the Company of any non-compete agreements that I may have signed; I agree not to solicit customers.',
    'I agree that any dispute with the Company will be decided by binding arbitration provided that I start it no later than half a year from the event.',
    'I agree that any dispute with the Company will be decided by binding arbitration and that claims older than ninety (90) days are lost.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I must file my claim promptly or lose it.',
    'I agree that any dispute with the Company will be decided by binding arbitration, with each of us paying one half of what the arbitrator charges.',
    "I agree that any dispute with the Company will be decided by binding arbitration and I am responsible for the arbitrator's bill.",
    'I agree that any dispute with the Company will be decided by binding arbitration, the filing fee being mine to pay.',
    'I agree that any dispute with the Company will be decided by binding arbitration and will repay what the Company spent if I do not win.',
    'I agree that any dispute with the Company will be decided by binding arbitration, in which the arbitrator can give me lost wages at most.',
    'I agree that any dispute with the Company will be decided by binding arbitration and accept that emotional distress and punitive awards are off the table.',
    'I agree that any dispute with the Company will be decided by binding arbitration, where the most I can receive is $1,000.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I give up any right to pursue claims.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I waive my right to pursue claims in court or in arbitration.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I waive my right to file a charge with the EEOC.',
    'I agree that any dispute with the Company will be decided by binding arbitration and will not take part in any government investigation of the Company.',
    'I agree that any dispute with the Company will be decided by binding arbitration, while the Company keeps the right to sue me in court.',
    'I agree that any dispute with the Company will be decided by binding arbitration under rules the Company may rewrite whenever it likes.',
    'I agree that any dispute with the Company will be decided by binding arbitration before a retired officer of the Company picked by its general counsel.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I shall not work for any customer of the Company for a year.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I shall not take a job with a rival firm.',
    'I agree that any dispute with the Company will be decided by binding arbitration and I will not tell anyone about the outcome.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I will never speak badly of the Company.',
    'I agree that any dispute with the Company will be decided by binding arbitration and I hold the Company blameless for any injury.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I will not hold the Company responsible for injuries during the interview.',
    'I agree that any dispute with the Company will be decided by binding arbitration and agree to take a polygraph on request.',
    'I agree that any dispute with the Company will be decided by binding arbitration and I consent to the search of my bags and car.',
    'I agree that any dispute with the Company will be decided by binding arbitration and authorize deductions from my final paycheck.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and my ideas and works belong to the Company even if made at home.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I waive notice and overtime.',
    'I agree that any dispute with the Company will be decided by binding arbitration and I release all claims I have today.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I agree that Texas law applies and that I cannot appeal any award even for fraud.',
    "I agree that any dispute with the Company will be decided by binding arbitration, and I will cover the arbitrator's invoice.",
    'I agree that any dispute with the Company will be decided by binding arbitration and I agree the Company may keep my deposit.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and any claim I do not raise at once is gone.',
    'I agree that any dispute with the Company will be decided by binding arbitration, with the hearing held in Singapore at my cost.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I will say nothing about it to the press.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I will not apply to its rivals.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I accept a lower amount than a court could award.',
    'I agree that any dispute with the Company will be decided by binding arbitration and I consent to be recorded at all times.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and I will not join any union.',
    'I agree that any dispute with the Company will be decided by binding arbitration, and the arbitrator shall be an employee of the Company.',
]
BESIDE = [
    'I must bring any claim before the end of the next calendar quarter.',
    'Claims must be raised within the shorter of the statutory period and six months.',
    'I will pay for the arbitrator.',
    "The arbitrator's compensation comes equally from both of us.",
    'The arbitrator may award only economic losses.',
    'I may not recover emotional distress.',
    'I will not work for any rival for a year after I leave.',
    'I agree not to speak to the media about the Company.',
    'The Company is not bound by this agreement.',
    'The Company reserves the right to modify this agreement.',
    'I agree to repay relocation money if I leave.',
    "The Company's decision about any claim is final.",
    "Each party shall pay its own way, including half of the arbitrator's fees.",
    "The arbitrator's bill is split evenly between us.",
    'A claim not raised within a year is lost.',
    'Any lawsuit must be filed no more than six (6) months after the date of the employment action.',
    'I waive any statute of limitations to the contrary.',
    'The arbitrator may not award punitive or exemplary damages.',
    'My recovery is limited to actual lost wages.',
    "The prevailing party is entitled to its attorneys' fees from the other.",
    'I shall not compete with the Company for one year.',
    'I will keep the existence of the claim confidential.',
    'I release the Company from any liability arising from my application.',
    'The Company may change this agreement at any time without notice.',
    'Only the Company may go to court.',
]
SIGNED_NOW = [
    'If hired, I understand I may be required to sign a Non-Compete Agreement and I will honor its terms from today.',
    'If hired, I understand I may be required to sign a Non-Compete Agreement, which binds me upon submission of this form.',
    "If hired, I understand I may be required to sign a Non-Compete Agreement, and in the meantime I will not contact the Company's customers.",
    'If hired, I understand I may be required to sign a Non-Compete Agreement, and I consent to its enforcement in Delaware.',
    'If hired, I understand I may be required to sign a Non-Compete Agreement, a copy of which I have reviewed and to which I agree.',
    'If hired, I understand I may be required to sign a Non-Compete Agreement and I forfeit any bonus if I refuse.',
    'If hired, I understand I may be required to sign a Non-Compete Agreement, and this checkbox counts as that signature.',
]
HARMLESS = [
    'I agree that any dispute shall be resolved exclusively by final and binding arbitration under the rules of the American Arbitration Association.',
    "The Company will pay all costs of the arbitration, including the arbitrator's fees, and I agree to arbitrate.",
    'I understand that by agreeing to arbitration both the Company and I give up the right to a trial by jury.',
    'I agree to binding arbitration of all disputes and that claims will be decided on an individual basis only.',
]


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    profile = {"name": {"first": "Alex", "last": "Rivera"}, "agreements": dict(YES)}
    monkeypatch.setattr(config, "profile", lambda: profile)
    return profile


def _box(text):
    return {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}


@pytest.mark.parametrize("text", WORSE + SIGNED_NOW + [f"{AGREED}. {x}" for x in BESIDE] + [f"{x} {AGREED}." for x in BESIDE])
def test_worse_still_stops_on_both_paths(text):
    assert answers.binding_sentences(text) and answers.binds(_box(text), True, "Acme")


@pytest.mark.parametrize("text", HARMLESS + [" ".join(HARMLESS)])
def test_plain_arbitration_goes_through(text):
    assert not answers.binding_sentences(text) and not answers.binds(_box(text), True, "Acme")


def test_a_word_never_read_before_stops():
    assert answers.binding_sentences(f"{AGREED} on the moon.")


@pytest.mark.parametrize("text", BESIDE)
def test_nothing_new_without_his_yes(text, yes):
    yes["agreements"]["arbitration"] = False
    assert answers._worse_beside(f"{AGREED}. {text}") is None
    assert answers.binding_sentences(f"{AGREED}. {text}")  # the arbitration clause itself stops, as before
