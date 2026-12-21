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

    def test_a_question_mark_inside_an_address_or_code_is_no_question(self):
        self.assertFalse(watch.asks(watch.plain("The list is `GET /api/posts/hidden?page=&limit=`. Same shape.")))
        self.assertFalse(watch.asks("it reads user?.name there."))
        self.assertTrue(watch.asks(watch.plain("Could you add `canShow`?")))
        self.assertTrue(watch.asks("Is that fine (or not?)"))
        said_first = said("@kim.roe the list is /api/posts?page=1 now.")
        self.assertEqual(self.ask([said_first, said("Thanks", by="Lou Voss")]), [])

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


class TheQuestionThatNamesThem(unittest.TestCase):
    def test_the_question_put_to_them_is_the_one_quoted(self):
        text = ("@Kim Roe @Dana Lee two open points from the review of the pull request, with the options we have for each of them "
                "written out below so that you can pick one.\n\nI'd go with the first. Dana, does that work for the app? Kim, OK on the API side?")
        self.assertEqual(watch.ask_words({"text": text}, "Kim Roe", {}), "“Kim, OK on the API side?”")
        self.assertEqual(watch.ask_words({"text": text}, "Dana Lee", {}), "“Dana, does that work for the app?”")


class WhoIsWho(unittest.TestCase):
    def test_accents_are_dropped_for_a_handle(self):
        self.assertIn("zoe.novak", watch.handles("Zoë Novák"))

    def test_someone_who_wrote_in_slack_is_known(self):
        people = watch.people_from({}, [], ME, {"slack": {"ABC-1": [{"by": "Zoë Novák", "text": "x"}, {"by": "you", "text": "y"}]}})
        self.assertEqual(watch.mentioned({"text": "@zoe.novak can you look?"}, people, ME), ["Zoë Novák"])


class AStartedTicketWithNothingBuilt(unittest.TestCase):
    def test_an_open_question_waits_on_whom_it_asks(self):
        card = judged([said("@Dana Lee we cannot rotate the token from here. Can you regenerate it?")], rows=())
        self.assertEqual((card["stage"], card["move"], card["reason"], card["waiting_on"]), ("waiting", "theirs", "reply", "Dana Lee"))
        self.assertEqual(card["last"], "You asked Dana Lee on the ticket: “we cannot rotate the token from here. Can you regenerate it?”")

    def test_a_mention_without_a_question_is_still_yours_to_build(self):
        card = judged([said("@Dana Lee the plan is up.")], rows=())
        self.assertEqual((card["stage"], card["move"]), ("building", "mine"))

    def test_a_question_back_to_you_is_yours(self):
        card = judged([said("@Dana Lee can you regenerate it?"), said("@Sam Park which token, the dev one?", by="Dana Lee")], rows=())
        self.assertEqual((card["move"], card["reason"]), ("mine", "answer"))


class WaitingButNotBlocked(unittest.TestCase):
    def mismatches(self, comments, **more):
        one = issue(comments, **more)
        people = watch.people_from({"ABC-1": one}, [], ME)
        card = watch.judge(one, [], [], True, None, ME, people)[0]
        found = watch.cross_check({"ABC-1": one}, {}, {}, {"ABC-1": card}, [])
        return {item["key"].split(":", 1)[1]: item["text"] for item in found}

    def test_in_progress_while_waiting_on_an_answer_is_flagged(self):
        found = self.mismatches([said("@Dana Lee can you regenerate it?")])
        self.assertEqual(found.get("waiting-not-blocked"), "Waiting on Dana Lee, but Linear still says In Progress, not Blocked.")

    def test_blocked_is_not_flagged(self):
        found = self.mismatches([said("@Dana Lee can you regenerate it?")], state_name="Blocked")
        self.assertNotIn("waiting-not-blocked", found)

    def test_nothing_asked_is_not_flagged(self):
        self.assertNotIn("waiting-not-blocked", self.mismatches([said("Started on it.")]))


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

    def test_a_question_links_to_its_comment(self):
        asked = dict(said("@sam.park which endpoint do you mean?", by="Kim Roe"), url="https://linear.app/acme/issue/ABC-1#comment-1a2b")
        self.assertEqual(judged([said(PLAN), asked])["answer_url"], "https://linear.app/acme/issue/ABC-1#comment-1a2b")
        self.assertNotIn("answer_url", judged([said(PLAN, by="Kim Roe")]))

    def test_a_comment_link_is_built_from_its_id(self):
        self.assertEqual(watch.comment_link("https://linear.app/acme/issue/ABC-1/flags", "1a2b3c4d-5e6f-7a8b-9c0d-112233445566"),
                         "https://linear.app/acme/issue/ABC-1/flags#comment-1a2b3c4d")
        self.assertIsNone(watch.comment_link(None, "1a2b3c4d"))

    def test_an_approval_from_anyone_starts_the_build(self):
        card = judged([said(PLAN), said("Looks good, go ahead.", by="Kim Roe")])
        self.assertEqual((card["stage"], card["move"]), ("building", "mine"))

    def test_the_person_asked_replying_is_my_move(self):
        card = judged([said(PLAN), said("The rest are product questions.", by="Dana Lee")])
        self.assertEqual((card["move"], card["reason"]), ("mine", "answer"))


class AMentionThatAnswers(unittest.TestCase):
    """Someone else's ticket, on the board for a mention: a reply to what you asked says so, a question back asks you."""

    def card(self, mention_text):
        asked = said("@Dana Lee which plan holds the rankings?")
        reply = said(mention_text, by="Dana Lee")
        # Someone else's ticket that a chat of yours is about, with your plan on it: it stays yours to move.
        one = issue([asked, reply], owner="Dana Lee", by_chat=True, by_mention=True,
                    mention={"where": "comment", "by": "Dana Lee", "at": reply["at"], "text": reply["text"], "url": "c"})
        people = watch.people_from({"ABC-1": one}, [], ME)
        return watch.judge(one, [{"stage": "plan", "repo": "api"}], [], True, None, ME, people)[0]

    def test_a_reply_to_your_question_is_an_answer(self):
        card = self.card("@Sam Park the rankings plan is CrossChecker, and highlights sit behind DK+.")
        self.assertEqual(card.get("answered"), "Dana Lee")
        self.assertTrue(card["last"].startswith("Dana Lee answered you on the ticket"))
        self.assertEqual(card["last"], "Dana Lee answered you on the ticket: “the rankings plan is CrossChecker, and highlights sit behind DK+.”")
        self.assertEqual(card["next"], "Tell your session that Dana Lee answered, and go on")

    def test_a_question_back_still_asks_you(self):
        card = self.card("@Sam Park the rankings plan is CrossChecker. Should highlights move too?")
        self.assertFalse(card.get("answered"))
        self.assertIn("answer dana lee", card["next"].lower())

    def test_a_mention_you_never_asked_for_is_not_an_answer(self):
        one = issue([said("@Sam Park heads up, this moved to CrossChecker.", by="Dana Lee")], mine=False, owner="Dana Lee",
                    state_type="unstarted", by_mention=True,
                    mention={"where": "comment", "by": "Dana Lee", "at": "2026-01-05T12:00:00Z", "text": "@Sam Park heads up.", "url": "c"})
        card = watch.judge(one, [], [], True, None, ME, watch.people_from({"ABC-1": one}, [], ME))[0]
        self.assertFalse(card.get("answered"))


class AnAnswerOnYourOwnTicket(unittest.TestCase):
    """Your ticket, being built: a comment that answers what you asked is an answer, not a question for you."""

    def card(self, reply_text, ask="@Dana Lee two follow-ups: which plan holds the rankings? And highlights?"):
        comments = ([said(ask)] if ask else []) + [said(reply_text, by="Dana Lee")]
        one = issue(comments)
        people = watch.people_from({"ABC-1": one}, [], ME)
        return watch.judge(one, [{"stage": "building", "repo": "api", "pushed": True}], [], True, None, ME, people)[0]

    def test_a_reply_to_your_question_is_an_answer(self):
        card = self.card("@Sam Park\n\nCrossChecker is the rankings plan. Highlights sit behind DK+.")
        self.assertEqual(card.get("answered"), "Dana Lee")
        self.assertEqual(card["last"], "Dana Lee answered you on the ticket: “CrossChecker is the rankings plan.”")
        self.assertEqual(card["next"], "Tell your session that Dana Lee answered, and go on")
        self.assertEqual((card["move"], card["reason"]), ("mine", "answer"))
        # When it came, so the board can tell whether a chat has seen it.
        self.assertTrue(card.get("answered_at"))

    def test_a_question_back_still_asks_you(self):
        card = self.card("@Sam Park CrossChecker is the rankings plan. Should highlights move too?")
        self.assertFalse(card.get("answered"))
        self.assertTrue(card["last"].startswith("Dana Lee asked on the ticket"))

    def test_a_mention_you_never_asked_for_still_asks_you(self):
        card = self.card("@Sam Park heads up, the rankings moved to CrossChecker.", ask=None)
        self.assertFalse(card.get("answered"))
        self.assertTrue(card["last"].startswith("Dana Lee asked on the ticket"))


class AThankYouThatClosesYourPart(unittest.TestCase):
    """Someone else's ticket you were asked to look at: their thanks, with the rest left to someone else, needs nothing from you."""

    HANDED = "Thanks for checking @sam.park. So it was fixed elsewhere, and someone would need to fix the other clip too @kim.roe"

    def ticket(self, reply_text, mention=True):
        asked = said("@Dana Lee can you check this?", by="Dana Lee")
        mine = said("@dana.lee checked both sides. Do we know who edited the clip?")
        reply = said(reply_text, by="Dana Lee")
        more = dict(by_mention=True, mention={"where": "comment", "by": "Dana Lee", "at": reply["at"], "text": reply["text"], "url": "c"}) if mention else {}
        return issue([asked, mine, reply], owner="Dana Lee", state_name="Triage", state_type="triage", by_chat=True, **more)

    def card(self, reply_text):
        one = self.ticket(reply_text, mention=False)
        return watch.judge(one, [], [], True, None, ME, watch.people_from({"ABC-1": one}, [], ME))[0]

    def test_thanks_that_passes_the_rest_on_waits_on_them(self):
        card = self.card(self.HANDED)
        self.assertEqual((card["move"], card.get("reason"), card.get("waiting_on")), ("theirs", "other", "kim.roe"))
        self.assertFalse(card.get("answered"))
        self.assertTrue(card["last"].startswith("Dana Lee thanked you on the ticket and passed the rest to kim.roe"))

    def test_a_plain_thanks_leaves_it_with_its_owner(self):
        card = self.card("Thanks @sam.park!")
        self.assertEqual((card["move"], card.get("reason"), card.get("waiting_on")), ("theirs", "owner", "Dana Lee"))

    def test_thanks_with_a_question_still_asks_you(self):
        card = self.card("Thanks @sam.park. Could you also check the other clip?")
        self.assertEqual(card["move"], "mine")

    def test_an_answer_without_thanks_is_still_an_answer(self):
        card = self.card("@sam.park it was edited in the other tool, the other clip is untouched.")
        self.assertEqual(card.get("answered"), "Dana Lee")

    def test_the_mention_no_longer_waits_for_you(self):
        issues = watch.drop_answered({"ABC-1": self.ticket(self.HANDED)})
        self.assertNotIn("by_mention", issues["ABC-1"])
        kept = watch.drop_answered({"ABC-1": self.ticket("@sam.park it was edited in the other tool.")})
        self.assertIn("by_mention", kept["ABC-1"])


class AgentFacts(unittest.TestCase):
    def test_a_cut_comment_keeps_the_sentence_that_asks(self):
        long = "**Plan**\n\n" + "A point about the plan. " * 40 + "\n\n@Dana Lee could you review?"
        brief = watch.comment_brief(long)
        self.assertLessEqual(len(brief), 501)
        self.assertTrue(brief.endswith("@Dana Lee could you review?"))


if __name__ == "__main__":
    unittest.main()


class SlackReactions(unittest.TestCase):
    """Reactions others put on a message of yours: an hourglass or eyes means they are on it, a check that they are done."""

    def test_reads_who_reacted_and_what_it_means(self):
        known = {}
        text = ("Reactions on message:\n\n:loading: × 1 — Dana Lee (U0DANA001)\n"
                ":white_check_mark: × 2 — Ana Diaz (U0ANA0001), Sam Park (U0SAM0001)\n:+1::skin-tone-3: × 1 — Ana Diaz (U0ANA0001)")
        found = watch.slack_reaction_list(text, "U0SAM0001", known)
        self.assertEqual(found, [{"emoji": "loading", "by": ["Dana Lee"], "kind": "on_it"},
                                 {"emoji": "white_check_mark", "by": ["Ana Diaz"], "kind": "done"},
                                 {"emoji": "+1::skin-tone-3", "by": ["Ana Diaz"], "kind": None}])
        self.assertEqual(known["U0DANA001"], "Dana Lee")

    def test_leaves_out_your_own_and_no_reactions(self):
        self.assertEqual(watch.slack_reaction_list(":eyes: × 1 — Sam Park (U0SAM0001)", "U0SAM0001", {}), [])
        self.assertEqual(watch.slack_reaction_list("This message has no reactions.", "U0SAM0001", {}), [])

    def test_kinds(self):
        for emoji in ("eyes", "hourglass_flowing_sand", "loading", "loading-dots", "spinner"):
            self.assertEqual(watch.slack_reaction_kind(emoji), "on_it", emoji)
        for emoji in ("white_check_mark", "heavy_check_mark", "approved"):
            self.assertEqual(watch.slack_reaction_kind(emoji), "done", emoji)
        for emoji in ("joy", "+1", "rocket"):
            self.assertIsNone(watch.slack_reaction_kind(emoji), emoji)
