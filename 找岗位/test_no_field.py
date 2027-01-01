"""岗位名里只有公司名、没写方向的暑期项目也要看。"""
import test_board  # noqa: F401  先导入它：把资料夹换成临时的
import pytest

import boards

FOCUS = {"titles": [r"\bdata\b", r"\binvest", r"^(?:[\W\d_]*(?:summer|intern(?:ship)?s?|program|general|the|for|and|group)\b)+[\W\d_]*$"],
         "exclude": [r"\btax\b|audit|mechanical"]}


def take(title, company, place="New York, NY"):
    return boards.wanted({"title": title, "url": "", "location": place, "posted": ""}, FOCUS, None, None, {"level": "master"}, company)


@pytest.mark.parametrize("title, company, place", [
    ("2027 Acme Capital Summer Internship – CT / NYC", "Acme Capital", "Rowayton, CT; New York, NY"),
    ("Rother Summer Internship", "Rother Markets LLC", "Chicago, IL"),
    ("FRP Internship - Summer 2027", "Foundation Risk Partners", "Irvine, CA"),
    ("2027 The Oglethorpe Group General Summer Internship", "Oglethorpe", "New York, NY"),
    ("Oglethorpe’s Summer Internship", "Oglethorpe", "New York, NY"),
    ("LISC Indianapolis Intern", "LISC", "Indianapolis, IN"),
    ("2027 Graham Capital Summer Internship – CT / NYC", "Graham Capital Management", "Rowayton, Connecticut; New York"),  # 地点写全称
    ("2027 Summer Intern - Mt Pleasant, PA", "Acme", "Mt Pleasant, Pennsylvania"),
    ("New York City Internship - Summer 2027", "Acme", "New York"),
    ("Summer 2027 Internship", "Acme Capital", "Dallas, TX"),  # 本来就要的照旧要
])
def test_a_programme_named_only_after_the_company(title, company, place):
    assert take(title, company, place)


@pytest.mark.parametrize("title, company", [
    ("Langdon Engineering Intern", "Langdon Engineering"),  # 公司名说得出是哪一行：不去掉
    ("Summer Nursing Intern", "Acme Nursing"),
    ("Acme Tax Internship", "Acme"),  # 要排除的词看整个岗位名
    ("Tax Internship", "Acme Tax"),
    ("Acme Safety Intern", "Acme"),
    ("Acme Research Internship", "Acme"),
    ("Acme Summer Internship", "Other Company"),  # 不是这家的名字，不去掉
    ("Acme Internship - Fall 2027", "Acme"),
    ("2026 Acme Summer Internship", "Acme"),
])
def test_everything_else_as_before(title, company):
    assert not take(title, company)


def test_without_a_company_nothing_changes():
    assert not take("Acme Summer Internship", "") and take("Data Intern", "")


def test_the_place_goes_too_but_not_a_word_that_only_looks_like_one():
    assert boards.plain("2027 Graham Summer Internship – CT / NYC", "Graham Capital Management", "Rowayton, CT; New York, NY").split() == ["2027", "Summer", "Internship", "–", "/"]
    assert boards.plain("Data Intern", "Database Inc", "Austin, TX") == "Data Intern"


@pytest.mark.parametrize("title, company", [
    ("Willow Summer Intern 2027", "Willow Creek Community Church Inc"),
    ("BJC Internship", "Baptist Joint Committee"),
    ("Body Balance Internship Opportunities", "Body Balance Physical Therapy"),
    ("Performing Arts Intern", "Your Performing Arts Center"),
    ("Immunology Intern", "La Jolla Institute for Immunology"),
    ("Human Services Intern", "Northwest Human Services, Inc."),
])
def test_a_church_or_a_clinic_that_names_no_field(title, company):
    assert not take(title, company)
    assert take("Data Intern", company)  # 写了方向的照旧
