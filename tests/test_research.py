"""Researcher: facts come from sources, code checks every number against the source it cites, and the
script may only say numbers the fact sheet backs."""

import json
import time

import httpx

from src import channels, db, research
from src.agents.post_maker import PostMakerAgent
from src.agents.uploader import build_metadata
from src.planner.schema import ChapterNarration
from src.research import Doc, Fact
from tests.factories import make_narration, make_plan
from tests.fakes import FakeLLM, FakeResearch
from tests.test_planning_postmaker import planned

BING = b"""<?xml version="1.0"?><rss><channel>
<item><title>Honda QC1 launched in India</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url=https%3a%2f%2fwww.autonews.example%2fqc1</link>
<description>Honda QC1 price starts at Rs 90,708 with 80 km range.</description><pubDate>Thu, 29 Oct 2026 07:00:00 GMT</pubDate></item>
<item><title>Video</title><link>http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fwww.youtube.com%2fwatch</link>
<description>x</description></item>
</channel></rss>"""
GOOGLE = """<?xml version="1.0"?><rss><channel>
<item><title>होंडा QC1: कीमत ₹90,708, 80 km रेंज - Prabhat Khabar</title><link>https://news.google.com/rss/articles/abc</link>
<pubDate>Thu, 29 Oct 2026 07:00:00 GMT</pubDate><source url="https://www.prabhatkhabar.com">Prabhat Khabar</source></item>
</channel></rss>""".encode()
ARTICLE = (
    "<html><body><article><h1>Honda QC1 launched</h1>"
    + "<p>The Honda QC1 electric scooter is priced at Rs 90,708 (ex-showroom). It has a 1.5 kWh fixed battery "
    "and a claimed range of 80 km. Top speed is 50 km/h.</p>"
    "<p>Bookings are open at Honda dealerships across India, and deliveries begin next month in Delhi, "
    "Mumbai, Bengaluru, Pune and Hyderabad, the company said in a statement on Thursday.</p>"
    "<p>The scooter gets an LCD display, USB charging, LED lights and a 26 litre under-seat storage space, "
    "aimed at short city commutes for students and office workers.</p>" + "</article></body></html>"
)


def _transport():
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "bing.com/news" in url:
            return httpx.Response(200, content=BING)
        if "news.google.com" in url:
            return httpx.Response(200, content=GOOGLE)
        if "autonews.example" in url:
            return httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html"})
        if "wikipedia.org" in url:
            if request.url.params.get("list") == "search":
                return httpx.Response(200, json={"query": {"search": [{"title": "Honda QC1"}]}})
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": {"1": {"extract": "The Honda QC1 is an electric scooter sold in India."}}
                    }
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_gather_reads_articles_headlines_and_wikipedia():
    with httpx.Client(transport=_transport()) as client:
        docs = research.gather("Honda QC1", "hi", client)
    kinds = [d.kind for d in docs]
    assert kinds[0] == "news" and "wiki" in kinds and "headline" in kinds
    article = docs[0]
    assert (
        article.site == "autonews.example" and "1.5 kWh" in article.text
    )  # the full article, not the snippet
    assert not any("youtube.com" in d.url for d in docs)  # videos aren't sources
    head = next(d for d in docs if d.kind == "headline")
    assert head.site == "prabhatkhabar.com" and not head.title.endswith("Prabhat Khabar")


def test_network_failures_give_no_sources_not_errors():
    def down(request):
        raise httpx.ConnectError("offline")

    with httpx.Client(transport=httpx.MockTransport(down)) as client:
        assert research.gather("anything", "hi", client) == []


def test_facts_are_checked_against_the_source_they_cite():
    docs = [
        Doc("autonews.example", "https://a", "QC1", "The Honda QC1 costs Rs 90,708 and has an 80 km range."),
        Doc("en.wikipedia.org", "https://w", "QC1", "Honda Motor Co. is a Japanese company founded in 1948."),
    ]
    facts = [
        Fact(fact="Honda QC1 costs Rs 90,708", source=1),  # ✔
        Fact(fact="Honda QC1 range is 80 km", source=1),  # ✔
        Fact(fact="Honda QC1 costs Rs 95,000", source=1),  # ✘ number not in the source
        Fact(fact="Honda QC1 range is 80 km", source=2),  # ✘ wrong source
        Fact(fact="Honda QC1 has an 80 kWh battery", source=1),  # ✘ same number, different unit
        Fact(fact="Honda was founded in 1948", source=2),  # ✔
        Fact(fact="Honda QC1 costs Rs 90,708", source=7),  # ✘ no such source
        Fact(fact="The scooter is the fastest in Asia", source=1),  # ✘ not what the source says
    ]
    kept = [f["fact"] for f in research.checked(facts, docs)]
    assert kept == ["Honda QC1 costs Rs 90,708", "Honda QC1 range is 80 km", "Honda was founded in 1948"]


def test_values_understand_indian_scales():
    assert research.values("₹1.2 लाख")[0][0] == research.values("Rs 1,20,000")[0][0] == 120000
    assert research.values("6.2 लाख करोड़")[0][0] == 6.2e12


def test_script_numbers_must_come_from_the_facts():
    facts = [{"fact": "Honda QC1 costs Rs 90,708 and has an 80 km range", "site": "a", "url": "https://a"}]
    ok = research.unsupported_numbers
    assert ok("इसकी कीमत ₹90,708 है", facts) == []
    assert ok("कीमत लगभग 91 हज़ार रुपये है", facts) == []  # rounding is fine
    assert ok("रेंज 80 km है", facts) == []
    assert ok("कीमत ₹1.2 लाख है", facts) == ["₹1.2 लाख"]  # invented
    assert ok("रेंज 80 kWh है", facts) == ["80 kWh"]  # wrong unit
    assert ok("3 तरीके देखिए", facts) == []  # counting needs no source
    assert ok(f"{time.gmtime().tm_year} में लॉन्च हुआ", facts) == []  # this year
    assert ok("1999 में शुरू हुआ", facts) == ["1999"]
    assert ok("40% सस्ता", facts) == ["40%"]


def test_run_caches_for_a_day_per_topic_and_language(tmp_path, monkeypatch):
    from src.research import FactSheet

    calls = []
    doc = Doc("a.example", "https://a.example/x", "t", "The scooter costs Rs 90,708 in India today.")
    monkeypatch.setattr(research, "gather", lambda q, lang, client=None: calls.append((q, lang)) or [doc])
    cache = tmp_path / "research.json"
    llm = FakeLLM(FactSheet=[FactSheet(facts=[Fact(fact="The scooter costs Rs 90,708", source=1)])] * 5)
    a = research.run(llm, "Honda QC1", "hi", cache)
    b = research.run(llm, "Honda QC1", "hi", cache)
    assert [f["fact"] for f in a["facts"]] == ["The scooter costs Rs 90,708"] and b == a
    research.run(llm, "Bolero 2027", "hi", cache)  # another topic: searched again
    research.run(llm, "Bolero 2027", "en", cache)  # another language too
    assert calls == [("Honda QC1", "hi"), ("Bolero 2027", "hi"), ("Bolero 2027", "en")]
    cache.write_text("[1, 2]")  # a broken cache is ignored
    assert research.run(llm, "Bolero 2027", "en", cache) is not None


def test_an_outage_means_no_research_not_a_strict_empty_sheet(tmp_path, monkeypatch):
    def down(request):
        raise httpx.ConnectError("offline")

    cache = tmp_path / "research.json"
    with httpx.Client(transport=httpx.MockTransport(down)) as client:
        assert research.run(FakeLLM(), "Honda QC1", "hi", cache, client) is None
    assert not cache.exists()  # nothing cached: the next attempt searches again

    def broken_llm(*a, **k):
        raise RuntimeError("model crashed")

    monkeypatch.setattr(research, "gather", lambda q, lang, client=None: [Doc("a", "https://a", "t", "x")])
    llm = FakeLLM()
    llm.structured = broken_llm
    assert research.run(llm, "Honda QC1", "hi", cache) is None


def test_brief_tells_the_writer_what_it_may_say():
    assert "don't state specific prices" in research.brief_block([])
    block = research.brief_block([{"fact": "QC1 costs Rs 90,708", "site": "autonews.example"}])
    assert "1. QC1 costs Rs 90,708 (autonews.example)" in block and "Never invent" in block


FACTS = {
    "query": "q",
    "facts": [
        {"fact": "The laptop costs Rs 50,000", "site": "tech.example", "url": "https://tech.example/x"}
    ],
}


def _write_short(make_ctx, settings, narr, rewrites, data=FACTS):
    vid = planned(settings, "short", make_plan())
    llm = FakeLLM(Narration=[narr], ChapterNarration=rewrites)
    fake = FakeResearch(data)
    PostMakerAgent(make_ctx(llm=llm, research=fake)).run()
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
    return v, llm, fake


def test_invented_numbers_are_rewritten_then_cut(make_ctx, settings):
    narr = make_narration(n_sentences=9)
    narr.sentences[2] = "This laptop costs Rs 75,000 in India and sells out fast every single week."
    narr.sentences[4] = "The battery lasts 19 hours on one charge according to the maker today here."
    fixed = list(narr.sentences)
    fixed[2] = "This laptop costs Rs 50,000 in India and sells out fast every single week."  # now backed
    # sentence 5 still unbacked after the rewrite → cut
    v, llm, fake = _write_short(make_ctx, settings, narr, [ChapterNarration(sentences=fixed)] * 3)
    text = " ".join(s["narration"] for s in v.script["segments"])
    assert "50,000" in text and "75,000" not in text and "19 hours" not in text
    assert fake.queries and fake.queries[0][0]
    prompt = llm.calls[0][1][0]["content"]
    assert "Verified facts" in prompt and "Rs 50,000" in prompt  # the writer saw the sheet
    assert v.artifacts.get("research", "").endswith("research.json") or not v.artifacts.get("research")


def test_research_off_changes_nothing(make_ctx, settings):
    narr = make_narration(n_sentences=9)
    narr.sentences[2] = "This laptop costs Rs 75,000 in India and sells out fast every single week."
    v, llm, _ = _write_short(make_ctx, settings, narr, [], data=None)
    assert "75,000" in " ".join(s["narration"] for s in v.script["segments"])
    assert "Verified facts" not in llm.calls[0][1][0]["content"]


def test_sources_go_into_the_description(tmp_path):
    path = tmp_path / "research.json"
    path.write_text(json.dumps(FACTS))
    v = db.Video(format="short", plan={}, language="hi", channel="x",
                 script={"title": "T", "description": "D", "hashtags": []}, artifacts={"research": str(path)})  # fmt: skip
    _, description, _ = build_metadata(v)
    assert "Sources:\n• tech.example: https://tech.example/x" in description
    v.artifacts = {}
    assert "Sources" not in build_metadata(v)[1]


def _hindi_short(settings, make_ctx, polished):
    from src.agents.post_maker import PolishedLines

    channels.update(settings, "aiguru-hi", {"enabled": True})
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump(), "hi", "aiguru-hi").id
    narr = make_narration(n_sentences=9)
    narr.sentences[3] = "इसकी कीमत 50,000 रुपये है और यह हर हफ्ते तेज़ी से बिक जाता है आज।"
    llm = FakeLLM(Narration=[narr], PolishedLines=[polished(narr.sentences)] if polished else [])
    PostMakerAgent(make_ctx(llm=llm, research=FakeResearch(FACTS))).run()
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
    return v, narr, llm, PolishedLines


def test_hindi_scripts_get_a_polish_pass(make_ctx, settings):
    from src.agents.post_maker import PolishedLines

    def nicer(sents):
        return PolishedLines(sentences=[s.replace("बिक जाता है आज", "बिक जाता है") for s in sents])

    v, _, llm, _ = _hindi_short(settings, make_ctx, nicer)
    text = " ".join(s["narration"] for s in v.script["segments"])
    assert "बिक जाता है" in text and "बिक जाता है आज" not in text
    assert any(name == "PolishedLines" for name, _ in llm.calls)


def test_a_polish_that_changes_a_number_is_rejected(make_ctx, settings):
    from src.agents.post_maker import PolishedLines

    def sneaky(sents):  # every attempt changes the price
        return PolishedLines(sentences=[s.replace("50,000", "45,000") for s in sents])

    channels.update(settings, "aiguru-hi", {"enabled": True})
    with db.session(settings.db_path) as ses:
        vid = db.create_video(ses, None, "short", make_plan().model_dump(), "hi", "aiguru-hi").id
    narr = make_narration(n_sentences=9)
    narr.sentences[3] = "इसकी कीमत 50,000 रुपये है और यह हर हफ्ते तेज़ी से बिक जाता है आज।"
    llm = FakeLLM(Narration=[narr], PolishedLines=[lambda m: sneaky(narr.sentences)] * 5)
    PostMakerAgent(make_ctx(llm=llm, research=FakeResearch(FACTS))).run()
    with db.session(settings.db_path) as ses:
        text = " ".join(s["narration"] for s in ses.get(db.Video, vid).script["segments"])
    assert "50,000" in text and "45,000" not in text  # the original lines are kept
    feedback = [m for name, m in llm.calls if name == "PolishedLines"][-1][-1]["content"]
    assert "changed a number" in feedback


def test_english_channels_are_not_polished(make_ctx, settings):
    vid = planned(settings, "short", make_plan())
    llm = FakeLLM(Narration=[make_narration()])
    PostMakerAgent(make_ctx(llm=llm)).run()
    assert not any(name == "PolishedLines" for name, _ in llm.calls)
    with db.session(settings.db_path) as ses:
        assert ses.get(db.Video, vid).script


def test_the_fact_checker_judges_claims_against_the_sheet(make_ctx, settings):
    planned(settings, "short", make_plan())
    llm = FakeLLM(Narration=[make_narration()])
    PostMakerAgent(make_ctx(llm=llm, research=FakeResearch(FACTS))).run()
    system = next(s for s, (name, _m) in zip(llm.systems, llm.calls, strict=True) if name == "ClaimsReview")
    assert "verified facts do not state" in system


def test_number_check_edge_cases():
    facts = [
        {
            "fact": "Honda QC1 costs Rs 90,708, has an 80 km range and launched in 2025",
            "site": "a",
            "url": "u",
        }
    ]
    flag = lambda text: research.unsupported_numbers(text, facts, year=2026)  # noqa: E731
    for fine in ["Here are 3 ways to save", "In 2026 the price rose", "5G नेटवर्क पर", "iPhone 17 आ गया",
                 "शाम 2:30 बजे", "Rs.90,708 में मिलता है", "रेंज 80 है", "2025 में लॉन्च", "5 tips for you"]:  # fmt: skip
        assert flag(fine) == [], fine
    assert flag("कीमत ₹2,000 है") == ["₹2,000"]  # a year in the facts doesn't back an amount
    assert flag("इसकी रेंज 500 km है") == ["500 km"]
    assert flag("20% लोग") == ["20%"]
    assert flag("सिर्फ ₹5 में") == ["₹5"]  # money is not a count
    assert flag("डेढ़ लाख रुपये") == ["डेढ़ लाख"]  # an amount in words must be in digits to be checked
    assert flag("Ollama supports over 100 open models") == ["100"]


def test_fact_check_handles_per_cent_and_hindi_sources():
    docs = [
        Doc("x", "u", "t", "Inflation rose to 5 per cent in November, data showed on Friday"),
        Doc("y", "u", "t", "Tata Nexon EV की कीमत 12.49 लाख रुपये से शुरू"),
        Doc("z", "u", "t", "launched in 2025 and has a 40 kWh battery"),
        Doc("w", "u", "t", "टाटा ने नई कार उतारी, बिक्री में तेजी"),
    ]
    facts = [
        Fact(fact="Inflation rose to 5% in November", source=1),
        Fact(fact="Tata Nexon EV price starts at ₹12.49 lakh", source=2),
        Fact(fact="Launched in 2025 with a 40 kWh battery", source=3),
        Fact(fact="Tata launched a car that flies", source=4),  # nothing to check it by
        Fact(fact="Tata Nexon price is ₹15 lakh", source=2),  # wrong number
    ]
    assert [f["fact"] for f in research.checked(facts, docs)] == [
        "Inflation rose to 5% in November",
        "Tata Nexon EV price starts at ₹12.49 lakh",
        "Launched in 2025 with a 40 kWh battery",
    ]


def test_an_unbacked_number_in_the_title_or_ends_never_fails_the_video(make_ctx, settings):
    from src.agents.post_maker import Rephrased

    vid = planned(settings, "short", make_plan())
    narr = make_narration(n_sentences=9)
    narr.title = "15 AI tools that run on your laptop"
    narr.sentences[0] = "Over 50 crore people now run AI models on their own laptops at home every day."
    narr.sentences[-1] = "Join our 25 lakh subscribers and follow for more practical AI tips every week."
    llm = FakeLLM(
        Narration=[narr],
        ChapterNarration=[ChapterNarration(sentences=list(narr.sentences))] * 5,  # the rewrite fixes nothing
        Rephrased=[
            Rephrased(sentence="AI tools that run on your laptop"),
            Rephrased(sentence="Many people now run AI models on their own laptops at home every day."),
            Rephrased(sentence="Follow for more practical AI tips every week and share this with a friend."),
        ]
        * 3,
    )
    PostMakerAgent(make_ctx(llm=llm, research=FakeResearch({"query": "q", "facts": []}))).run()
    with db.session(settings.db_path) as ses:
        v = ses.get(db.Video, vid)
    assert v.status == "scripted" and v.script["title"] == "AI tools that run on your laptop"
    text = [s["narration"] for s in v.script["segments"]]
    assert text[0].startswith("Many people") and "Follow for more" in text[-1]  # hook and CTA kept
    assert not any("crore" in t or "lakh" in t for t in text)


def test_lakh_crore_amounts_are_checked_as_one_amount():
    from src.research import unsupported_numbers

    facts = [{"fact": "सरकार ने ₹1.2 लाख करोड़ का बजट दिया"}]
    assert unsupported_numbers("बजट ₹1.2 लाख करोड़ है", facts) == []
    assert unsupported_numbers("बजट ₹1.2 करोड़ है", facts) == ["₹1.2 करोड़"]
    assert unsupported_numbers("बजट डेढ़ लाख करोड़ है", facts) == ["डेढ़ लाख"]


def test_credits_ignore_small_counts_and_years():
    from src.research import credits

    facts = [
        {"fact": "₹1.2 लाख करोड़ का बजट", "site": "pib.gov.in", "url": "https://pib.gov.in/x"},
        {"fact": "Released in 2019 with 3 cameras", "site": "b.com", "url": "https://b.com/y"},
    ]
    assert credits({"facts": facts}, "बजट ₹1.2 लाख करोड़ है, 3 बातें जानिए") == [
        "pib.gov.in: https://pib.gov.in/x"
    ]


def test_compound_amounts_are_spoken_right():
    from src.planner.numbers_hi import spoken_hindi

    assert spoken_hindi("₹1.2 लाख करोड़ का बजट") == "एक लाख बीस हज़ार करोड़ रुपये का बजट"
    assert spoken_hindi("₹16.99 लाख") == "सोलह लाख निन्यानवे हज़ार रुपये"


def test_a_title_never_keeps_an_unbacked_amount_even_after_every_fallback(monkeypatch):
    from types import SimpleNamespace

    from src.agents.post_maker import PostMakerAgent

    pm = PostMakerAgent.__new__(PostMakerAgent)
    pm._facts = [{"fact": "Tata Nexon EV launched in India"}]
    monkeypatch.setattr(pm, "_without_numbers", lambda s, c: "")
    monkeypatch.setattr(pm, "_brief", lambda plan: "")
    plan = SimpleNamespace(working_title="₹5 लाख की 3 कारें")
    title = pm._safe_title("₹5 लाख में बेस्ट 3 कारें", plan)
    assert not pm._unbacked(title)
    assert "लाख" not in title and "कारें" in title
    assert pm._safe_title("Nexon EV review", plan) == "Nexon EV review"


def test_a_sentence_broken_across_two_lines_is_joined():
    from src.agents.post_maker import mend_lines

    lines = [
        "डिज़ाइन में नई शैली है। स्मार्टफ़ोन कनेक्शन और ऐप-आधारित फीचर्स",
        "से यूज़र आसानी से चला पाते हैं।",
        "बजाज चेतक से तुलना करें।",
        "It has a large battery and",
        "fast charging too.",
    ]
    assert mend_lines(lines) == [
        "डिज़ाइन में नई शैली है। स्मार्टफ़ोन कनेक्शन और ऐप-आधारित फीचर्स से यूज़र आसानी से चला पाते हैं।",
        "बजाज चेतक से तुलना करें।",
        "It has a large battery and fast charging too.",
    ]
    assert mend_lines(["पहली बात।", "से शुरू होने वाली लाइन"]) == ["पहली बात।", "से शुरू होने वाली लाइन"]


def test_hindi_segments_never_start_mid_phrase():
    from src.planner.segmenter import pack

    text = (
        "ये लोग आपसे OTP मांगते हैं ताकि आपके बैंक अकाउंट से पैसे निकाल सकें। हैरानी की बात ये है कि "
        "कुछ मामलों में बिना OTP के भी कॉल मर्जिंग स्कैम से धोखाधड़ी हो रही है। एक बात याद रखें, कोई "
        "भी असली बैंक कर्मचारी आपसे कभी OTP नहीं मांगेगा।"
    )
    chunks = pack(text)
    starts = {c.split()[0] for c in chunks}
    assert not starts & {"से", "के", "की", "का", "को", "में", "ने", "भी", "है"}
    assert all(11 <= len(c.split()) <= 23 for c in chunks)


def test_a_description_must_speak_to_the_viewer():
    from src.agents.post_maker import description_problems

    assert description_problems("Visuals of bank buildings and digital transaction icons.")
    assert description_problems("Short script for an AI-assisted video about the National Awards.")
    assert not description_problems(
        "क्या बैंक में रखा आपका पैसा सुरक्षित है? जानिए लिक्विडिटी क्रंच का मतलब और DICGC आपकी जमा राशि कैसे बचाता है।"
    )


def test_unload_waits_and_ends_a_stuck_runner(monkeypatch):
    import src.llm as llm_mod

    calls = []

    class Stuck:
        def generate(self, **kw):
            calls.append(("generate", kw["keep_alive"]))

        def ps(self):
            return {"models": [{"model": "gemma4:12b"}]}

    class Gone(Stuck):
        def ps(self):
            return {"models": []}

    monkeypatch.setattr(llm_mod.subprocess, "run", lambda args, check: calls.append(("pkill", args[-1])))
    llm_mod.OllamaLLM("gemma4:12b", "http://x", client=Stuck()).unload(wait_s=0.01)
    assert calls[0] == ("generate", 0) and calls[-1][0] == "pkill" and "gemma4:12b" in calls[-1][1]
    calls.clear()
    llm_mod.OllamaLLM("gemma4:12b", "http://x", client=Gone()).unload(wait_s=1)
    assert calls == [("generate", 0)]
