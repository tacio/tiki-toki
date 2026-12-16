from __future__ import annotations

from tikitoki import ops, report, tags
from tikitoki.focus import Checker
from tikitoki.plan import PlanList
from tikitoki.store import Store
from tikitoki.stream import Stream


def test_what_is_a_tag() -> None:
    assert tags.split("write #work report #Client #work") == (
        "write report", ("work", "Client")
    )
    # A number, a word ending in #, or # alone are no tags; trailing dots are not kept.
    assert tags.of("fix bug #123 in C# # now") == ()
    assert tags.of("ship it #v1.2 #done.") == ("v1.2",)
    assert tags.split("#work") == ("", ("work",))


def test_normal_bare_and_key() -> None:
    assert tags.normal("write  #work report #work") == "write report #work"
    assert tags.normal("write #work report & review PR #oss") == (
        "write report #work & review PR #oss"
    )
    assert tags.normal("Q&A #prep") == "Q&A #prep"
    assert tags.normal(None) is None and tags.normal("  ") is None
    assert tags.bare("write report #work & review PR #oss") == "write report & review PR"
    assert tags.bare("#work") is None
    assert tags.key("Write Report #work") == tags.key("write report")


def test_intentions_keep_their_tags(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    part = ops.now(stream, "write #work report ~.04 #client", day_start + 1000)
    assert part.intent == "write report #work #client"
    assert part.planned == 3456  # the box still counts when tags follow it
    part = ops.now(stream, "+ review PR #oss", day_start + 1100)
    assert part.intents == ("write report #work #client", "review PR #oss")
    part = ops.now(stream, "- review PR", day_start + 1200)  # by name, tags or not
    assert part.intent == "write report #work #client"
    stream.label(part, "drafting #work")
    assert stream.current().label == "drafting #work"


def test_interruption_resumes_with_tags(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report #work", day_start + 1000)
    stream.interrupt(day_start + 1100)
    assert stream.interrupt(day_start + 1200).intent == "write report #work"


def test_plans_match_by_name(store: Store, stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    plans = PlanList(store, stream.profile)
    plan = plans.add("review PR ~.01 #oss")
    assert (plan.text, plan.planned) == ("review PR #oss", 864)
    assert plans.describe(plan) == "review PR #oss ~.0100"
    assert plans.describe(plan, with_tags=False) == "review PR ~.0100"
    # Typing the name alone is that plan, and takes its box.
    part = ops.now(stream, "Review PR", day_start + 1000)
    assert part.planned == 864
    assert PlanList.matching(plans.open(), part.intent) == plan
    assert ops.start_plan(stream, plan, day_start + 1100).intent == "review PR #oss"


def test_narrow_places_leave_tags_out(stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    ops.now(stream, "write report #work & review PR #oss", day_start + 1000)
    now = day_start + 1100
    assert report.tray_label(stream, now, "review PR #oss").startswith("review PR (+1) ")
    assert report.tray_label(stream, now).startswith("write report & review PR ")
    assert "#work" in report.status(stream, now)  # where there is room, they show


def test_learning_ignores_tags(store: Store, stream: Stream, day_start: int) -> None:
    stream.ensure_genesis(day_start)
    first = ops.now(stream, "write report #work", day_start + 1000)
    store.add_check(day_start + 1010, first.mark.id, first.intent, "Gedit", "yes")
    store.add_check(day_start + 1020, first.mark.id, first.intent, "Gedit", "yes")
    assert store.confirmations("Write report", "Gedit") == 2
    part = ops.now(stream, "write report", day_start + 2000)
    # A Gedit window opened in this slice is learned; tags make no difference.
    assert Checker(store, stream.settings).question(part, "Gedit", 5, day_start + 2010) is None
