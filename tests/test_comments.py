"""How the check reads ticket comments without a model: whom you asked, what to quote, who is who.

Run from the repository: python3 -m unittest discover tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tickets"))
import watch  # noqa: E402

ME = "Sam Park"
PLAN = ("**Plan**\n\n* Every response gets the new flags.\n* Built on top of ABC-2.\n\n**Questions**\n\n"
        "@Dana Lee could you review the plan and answer these?\n\n1. Is a separate grant OK?\n2. Should a suspension leave deleting alone?")


def said(text, by=None, at=None):
    said.clock += 1
    return {"text": text, "me": by is None, "by": by or ME, "at": at or "2026-01-05T10:%02d:00Z" % said.clock}


said.clock = 0


def issue(comments, **more):
    one = {"id": "ABC-1", "title": "Return the flags", "url": "u", "priority": 2, "state_name": "In Progress", "state_type": "started",
           "created": "2026-01-05T09:00:00Z", "updated": "2026-01-05T11:00:00Z", "comments": comments, "blocked_by": [], "blocks": [],
           "children": [], "mine": True, "owner": ME, "parent": None, "cycle": False, "known": True}
    one.update(more)
    return one


def judged(comments, rows=({"stage": "plan", "repo": "api"},), people=None):
    one = issue(comments)
    people = people if people is not None else watch.people_from({"ABC-1": one}, [], ME)
    return watch.judge(one, list(rows), [], True, None, ME, people)[0]


class WhomYouAsked(unittest.TestCase):
    def ask(self, comments, people=None):
        comment, who = watch.my_ask(comments, people or {}, ME)
        return who

    def test_a_cc_after_a_question_does_not_move_it(self):
        self.assertEqual(self.ask([said(PLAN), said("CC: @kim.roe we will probably work on this tomorrow.")]), ["Dana Lee"])

    def test_a_cc_alone_asks_no_one(self):
        self.assertEqual(self.ask([said("CC: @kim.roe we start tomorrow.")]), [])

    def test_a_later_question_wins(self):
        self.assertEqual(self.ask([said(PLAN), said("@kim.roe can you check the grant?")]), ["kim.roe"])

    def test_a_question_wins_over_a_later_mention(self):
        self.assertEqual(self.ask([said("@kim.roe can you check?"), said("@Dana Lee updated the plan.")]), ["kim.roe"])

    def test_a_mention_alone_counts_while_no_one_wrote_after(self):
        self.assertEqual(self.ask([said("@kim.roe the plan is up.")]), ["kim.roe"])
        self.assertEqual(self.ask([said("@kim.roe the plan is up."), said("Thanks", by="Lou Voss")]), [])

    def test_a_question_stays_open_until_the_person_asked_replies(self):
        asked = said("@Dana Lee could you review?")
        self.assertEqual(self.ask([asked, said("I have a thought.", by="Kim Roe")]), ["Dana Lee"])
        self.assertEqual(self.ask([asked, said("Looks fine.", by="Dana Lee")]), [])

    def test_a_handle_and_a_name_are_the_same_person(self):
        self.assertEqual(self.ask([said("@dana.lee could you review?"), said("Yes.", by="Dana Lee")]), [])

    def test_only_those_who_have_not_replied_are_waited_on(self):
        comments = [said("@dana.lee @kim.roe could you both review?"), said("Fine by me.", by="Kim Roe")]
        self.assertEqual(self.ask(comments), ["dana.lee"])

    def test_a_retracted_comment_is_left_out(self):
        comments = [said("@dana.lee @kim.roe updated: no new endpoint."), said("Ignore my last comment, it crossed with Kim's.")]
        self.assertEqual(self.ask(comments), [])

    def test_a_question_after_a_retraction_stands(self):
        comments = [said("@dana.lee @kim.roe updated."), said("Ignore my last comment."), said("@lou.voss Product questions. Could you confirm?")]
        self.assertEqual(self.ask(comments), ["lou.voss"])

    def test_my_own_full_name_is_not_someone_i_asked(self):
        self.assertEqual(watch.mentioned({"text": "hi @Sam Park and @Dana Lee"}, {}, ME), ["Dana Lee"])


class WhatIsQuoted(unittest.TestCase):
    def test_the_question_not_the_heading(self):
        self.assertEqual(watch.ask_words(said(PLAN), "Dana Lee", {}), "“could you review the plan and answer these?”")

    def test_through_to_the_question(self):
        comment = said("@lou.voss Product questions (Dana's point). Could you confirm?\n\n1. Can a suspended account delete?")
        self.assertEqual(watch.ask_words(comment, "lou.voss", {}), "“Product questions (Dana's point). Could you confirm?”")

    def test_the_question_alone_when_the_lead_in_is_long(self):
        comment = said("@lou.voss " + "This is a long lead-in about the roles and grants. " * 4 + "Could you confirm?")
        self.assertEqual(watch.ask_words(comment, "lou.voss", {}), "“Could you confirm?”")

    def test_no_question_falls_back_to_what_was_said_to_them(self):
        self.assertEqual(watch.ask_words(said("Done. @kim.roe the plan is up. More soon."), "kim.roe", {}), "“the plan is up.”")


class WhoIsWho(unittest.TestCase):
    def test_accents_are_dropped_for_a_handle(self):
        self.assertIn("zoe.novak", watch.handles("Zoë Novák"))

    def test_someone_who_wrote_in_slack_is_known(self):
        people = watch.people_from({}, [], ME, {"slack": {"ABC-1": [{"by": "Zoë Novák", "text": "x"}, {"by": "you", "text": "y"}]}})
        self.assertEqual(watch.mentioned({"text": "@zoe.novak can you look?"}, people, ME), ["Zoë Novák"])


class ThePlanCard(unittest.TestCase):
    def test_waiting_on_whom_the_plan_asks(self):
        card = judged([said(PLAN), said("CC: @kim.roe we will probably work on this tomorrow.")])
        self.assertEqual((card["move"], card["reason"], card["waiting_on"]), ("theirs", "reply", "Dana Lee"))
        self.assertEqual(card["last"], "You asked Dana Lee on the ticket: “could you review the plan and answer these?”")

    def test_someone_else_commenting_leaves_the_wait(self):
        card = judged([said(PLAN), said("One thought from the app side.", by="Kim Roe")])
        self.assertEqual((card["move"], card["reason"], card["waiting_on"]), ("theirs", "reply", "Dana Lee"))
        self.assertIn("Kim Roe commented on the ticket", card["last"])

    def test_someone_else_asking_me_is_my_move(self):
        card = judged([said(PLAN), said("@sam.park which endpoint do you mean?", by="Kim Roe")])
        self.assertEqual((card["move"], card["reason"]), ("mine", "answer"))

    def test_an_approval_from_anyone_starts_the_build(self):
        card = judged([said(PLAN), said("Looks good, go ahead.", by="Kim Roe")])
        self.assertEqual((card["stage"], card["move"]), ("building", "mine"))

    def test_the_person_asked_replying_is_my_move(self):
        card = judged([said(PLAN), said("The rest are product questions.", by="Dana Lee")])
        self.assertEqual((card["move"], card["reason"]), ("mine", "answer"))


class AgentFacts(unittest.TestCase):
    def test_a_cut_comment_keeps_the_sentence_that_asks(self):
        long = "**Plan**\n\n" + "A point about the plan. " * 40 + "\n\n@Dana Lee could you review?"
        brief = watch.comment_brief(long)
        self.assertLessEqual(len(brief), 501)
        self.assertTrue(brief.endswith("@Dana Lee could you review?"))


if __name__ == "__main__":
    unittest.main()
