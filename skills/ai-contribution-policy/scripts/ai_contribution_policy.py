#!/usr/bin/env python3
"""ai-contribution-policy: check whether an open source project allows
AI-assisted contributions, requires disclosure, or forbids them.

Run it before you fork, commit or open a pull request in someone else's repo:

    python3 ai_contribution_policy.py check owner/repo
    python3 ai_contribution_policy.py check https://github.com/owner/repo --json

Exit codes: 0 nothing stops you, 2 the project forbids AI contributions,
3 AI use must be disclosed, 1 the check failed.

Standard library only, Python 3.8 or newer. The policy reader started as the
one in fixhunt (https://github.com/Claniel/fixhunt, MIT license, same author)
and was extended here. See NOTICE in the repository.

Project page: https://github.com/Claniel/ai-contribution-policy
"""

from __future__ import annotations

import argparse
import html as htmllib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fnmatch import fnmatch
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

__version__ = "1.0.0"
HOME = "https://github.com/Claniel/ai-contribution-policy"
USER_AGENT = f"ai-contribution-policy/{__version__} (+{HOME})"
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"

# ---------------------------------------------------------------------------
# Verdicts
# ---------------------------------------------------------------------------

VERDICTS: Dict[str, Tuple[str, str, int]] = {
    "forbids": (
        "Forbids AI contributions",
        "The project does not accept contributions made with AI tools.",
        2,
    ),
    "disclosure": (
        "Allowed with disclosure",
        "AI help is allowed, but you must say that you used it, and usually how.",
        3,
    ),
    "allowed": (
        "Allowed with rules",
        "AI help is allowed. You are expected to review, understand and test the work yourself.",
        0,
    ),
    "agents": (
        "Agent instructions found",
        "No written AI rule, but the project ships instructions for coding agents, so AI help is expected.",
        0,
    ),
    "unclear": (
        "Mentions AI, no clear rule",
        "AI is mentioned in the contribution docs, but no clear rule was found. Read the lines below.",
        0,
    ),
    "none": (
        "No AI policy found",
        "Nothing about AI was found in the contribution docs. Follow the normal contribution rules.",
        0,
    ),
}

# strongest first: the first verdict with evidence wins
ORDER = ["forbids", "disclosure", "allowed", "agents", "unclear", "none"]
EXIT_ERROR = 1

# ---------------------------------------------------------------------------
# Which files hold a policy
# ---------------------------------------------------------------------------

TEXT_EXT = r"(?:\.(?:md|markdown|mdx|rst|txt|adoc|asciidoc|org))?"

# Files with instructions for coding agents. Their presence alone says the
# maintainers expect AI tools to work on the code.
AGENT_FILES = re.compile(
    r"^(?:agents?|claude|gemini|copilot-instructions)\.md$|^\.(?:cursorrules|windsurfrules|clinerules)$",
    re.I,
)

# A file named like an AI policy: AI_POLICY.md, ai-usage.md, LLM_POLICY.md,
# GENERATIVE_AI.md, AI.md ...
AI_POLICY_NAME = re.compile(
    r"^(?:ai|a\.i|llms?|genai|gen[_-]ai|generative[_-]?ai|artificial[_-]intelligence)"
    r"(?:[_-]?(?:contributions?|contributing|usage|use|tools?|assisted|assistance|generated|code|content|agents?))*"
    r"(?:[_-]?(?:polic(?:y|ies)|guidelines?|rules|disclosure|statement|covenant|agreement))?" + TEXT_EXT + r"$|"
    r"^(?:policy|guidelines?|rules)[_-](?:on[_-])?(?:ai|llms?|genai|generative[_-]ai)" + TEXT_EXT + r"$",
    re.I,
)

POLICY_FILES = re.compile(
    r"^(?:contributing|contribute|contribution[_-]guidelines|code[_-]of[_-]conduct|pull_request_template|"
    r"agents?|claude|gemini|copilot-instructions)" + TEXT_EXT + r"$|^\.(?:cursorrules|windsurfrules|clinerules)$",
    re.I,
)

# Folders whose files are read, in the repo and in the owner's ".github" repo.
SCAN_DIRS = ("", ".github", "docs")
TEMPLATE_DIRS = (".github/PULL_REQUEST_TEMPLATE", ".github/pull_request_template", "PULL_REQUEST_TEMPLATE",
                 "docs/PULL_REQUEST_TEMPLATE")
# Contribution guides split over several files. Only files named like a
# policy, a pull request guide or an index are read from these.
GUIDE_DIRS = ("docs/contributing", "contributing", "contributing-docs", "doc/contributing", ".github/contributing")
GUIDE_FILE = re.compile(r"(?:ai|llm|generat|polic|pull[_-]?request|patch|submit|index|readme|guidelines?)", re.I)

MAX_FILE_BYTES = 400_000


README = re.compile(r"^readme(?:\.(?:md|markdown|rst|txt|adoc|org))?$", re.I)


def is_policy_file(name: str) -> bool:
    return bool(POLICY_FILES.match(name) or AI_POLICY_NAME.match(name))


def is_agent_file(name: str) -> bool:
    return bool(AGENT_FILES.match(name))


def file_kind(path: str) -> str:
    """A short kind for a policy file: contributing, ai-policy, template, conduct, agents, guide."""
    name = path.rsplit("/", 1)[-1]
    low = path.lower()
    if AGENT_FILES.match(name):
        return "agents"
    if AI_POLICY_NAME.match(name):
        return "ai-policy"
    if "pull_request_template" in low:
        return "template"
    if re.match(r"code[_-]of[_-]conduct", name, re.I):
        return "conduct"
    if re.match(r"contribut", name, re.I):
        return "contributing"
    if re.match(r"readme(?:\.|$)", name, re.I):
        return "readme"
    return "guide"


# ---------------------------------------------------------------------------
# Reading sentences
# ---------------------------------------------------------------------------

# "AI" must be its own word written in capitals, so "maintain", "email",
# "AIR" and "Daily" never count.
AI_UPPER = re.compile(r"(?<![A-Za-z0-9_])(?:AI|A\.I\.|LLMs?|GenAI|Gen-AI)(?![A-Za-z0-9_])")
AI_WORDS = re.compile(
    r"\b(?:artificial intelligence|large language models?|language models?|chat ?gpt|"
    r"openai|copilot|claude|gemini|codex|generative|machine[- ]generated|"
    r"vibe[- ]?cod(?:e|ed|ing|ers?)|coding (?:agents?|assistants?)|code assistants?|"
    r"ai[- ](?:generated|assisted|written|authored|tools?|toolsets?|agents?|co-?authors?|"
    r"models?|policy|usage|disclosure|code|contributions?|slop))\b",
    re.I,
)

# "mob AI" in a game is about game logic, not about how code is written.
GAME_AI = re.compile(
    r"\b(?:mob|mobs|entity|entities|villagers?|npcs?|monsters?|creatures?|enemy|enemies|opponents?|"
    r"pathfinding|pathfinder|goals?|game|bot|computer|chess|player)\s+AI\b|"
    r"\bAI\s+(?:goals?|pathfinding|behaviou?rs?|navigation|targets?|tasks?|ticks?|selectors?|opponents?|players?|difficulty)\b",
    re.I,
)

CORE = (
    r"(?:AI|A\.I\.|LLMs?|GenAI|Gen-AI|generative (?:AI|tools?|models?)|(?:generative )?artificial intelligence|"
    r"large language models?|language models?|"
    r"chat ?GPT|GPT-?\d[\w.]*|GPT|copilot|claude(?: code)?|gemini|codex|cursor|windsurf|"
    r"coding agents?|code agents?|AI agents?|autonomous agents?|agentic tools?|coding assistants?|code assistants?|"
    r"AI assistants?|AI tools?|AI tooling|machine learning tools?|chatbots?)"
)

# AI in the sense of making the contribution: "AI-generated", "written with
# ChatGPT", "use of LLMs". "Add a new LLM provider" is a feature, not this.
AUTHORING = [
    re.compile(
        r"\b(?:AI|A\.I\.|LLMs?|GenAI|machine|bot|agent)[- ](?:generated|assisted|written|authored|created|produced|aided|"
        r"driven|powered|based|tools?|tooling|toolsets?|agents?|coding|code|contributions?|contributors?|slop|"
        r"co-?authors?|assistants?|assistance|use|usage|PRs?|pull requests?|patch(?:es)?|submissions?|output|"
        r"content|policy|policies|disclosure|involvement|help)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:generated|written|created|produced|authored|assisted|made|coded|designed|aided|helped|drafted|"
        r"generate|write|create|produce|author|draft)\b(?:\s+\S+){0,4}?\s+(?:by|with|using|through|via|from)\s+"
        r"(?:\S+\s+){0,3}?" + CORE + r"(?![\w-])",
        re.I,
    ),
    re.compile(
        r"\b(?:use|uses|using|used|usage|help|assistance|involvement|outputs?|relied on|rely on)\s+(?:of\s+|from\s+|on\s+)?"
        r"(?:\S+\s+){0,3}?" + CORE + r"(?![\w-])",
        re.I,
    ),
    re.compile(
        r"(?<![\w-])" + CORE + r"(?:\s+\S+){0,4}?\s+(?:to|for)\s+(?:generate|write|create|produce|author|code|make|draft|"
        r"open|submit|fix|find|modify|change|analy[sz]e|contribute|send|review|help)\b",
        re.I,
    ),
    re.compile(r"\bno\s+(?:AI|LLMs?)\b(?:\s*/\s*no\s+(?:AI|LLMs?))?\s+(?:for|in)\b", re.I),
    re.compile(
        r"\b(?:vibe[- ]?cod\w*|AI[- ]?slop|slop PRs?|generative AI|gen-?AI|(?:coding|code|AI) (?:agents?|assistants?)|"
        r"agentic (?:coding|tools?)|autonomous agents?|LLM tools?|AI tools?)\b",
        re.I,
    ),
]

FORBID = [
    re.compile(p, re.I)
    for p in (
        # declarations: "I have not used AI", "this PR does not include AI output"
        r"\b(?:have|has|did)\s+not\s+(?:\w+ly\s+)?(?:use|used|relied on|been using|involved?|included?)\b",
        r"\b(?:do|does)\s+not\s+(?:include|contain|involve)\b",
        # "do not use AI to write code", "never use AI in any way"
        r"\b(?:do not|don't|never)\s+(?:\w+ly\s+)?use\b[^.]{0,80}?\b(?:to|for|when|while)\s+(?:\w+\s+){0,2}?(?:write|writing|generate|generating|"
        r"create|creating|produce|producing|code|coding|author|make|submit|submitting|contribut\w*|PRs?|pull requests?|patch\w*|changes)\b",
        r"\b(?:do not|don't|never)\s+(?:\w+ly\s+)?use\b[^.]*\bin any (?:way|form|capacity)\b",
        r"\b(?:not|never)\s+(?:been\s+|be\s+)?(?:written|generated|created|produced|made|assisted|designed|coded|authored)\s+(?:\w+\s+)?(?:by|with|using)\b",
        r"\b(?:do not|don't|does not|doesn't|will not|won't|no longer|cannot|can't|can not|are not|aren't|is not|isn't)\s+"
        r"(?:\w+ly\s+)?(?:accept|accepting|allow|allowing|permit|merge|merging|welcome|welcoming|review|reviewing|consider)\b",
        r"\b(?:must|may|shall|should)\s+not\s+(?:be\s+)?(?:use|used|submit|submitted|open|opened|contain|include|incorporate|written|"
        r"generated|created|made|committed|contributed|merged|included|produced|authored)\b",
        r"\b(?:not|never)\s+(?:be\s+)?(?:accepted|allowed|permitted|authori[sz]ed|welcome|welcomed|merged|tolerated|reviewed|looked at)\b",
        r"\b(?:will|would|shall)\s+not\s+be\s+considered\b|\bwon't be considered\b",
        r"\b(?:is|are|be)\s+(?:strictly\s+|explicitly\s+|expressly\s+|completely\s+)?(?:prohibited|forbidden|banned|disallowed|unwelcome|rejected)\b",
        r"\b(?:is|are|be)\s+(?:\w+\s+)?(?:unacceptable|not acceptable)\b",
        r"\b(?:ban|bans|banned|prohibit|prohibits|forbid|forbids)\b",
        r"\bwill\s+be\s+(?:\w+ly\s+)?(?:closed|rejected|banned|blocked|ignored|refused)\b",
        r"\b(?:we|i)(?:'ll|\s+will)?\s+(?:\w+ly\s+)?(?:close|reject|refuse|ignore)\b",
        r"\b(?:ask|asking|request)\s+(?:that\s+)?(?:you\s+)?(?:to\s+)?not\s+(?:to\s+)?(?:open|submit|send|use|contribute|create|make|file)\b",
        r"^no\b[^.]{0,80}\b(?:is|are)\s+(?:\w+ly\s+)?(?:allowed|permitted|accepted|welcome)\b",
        r"\b(?:certify|confirm|declare|attest|affirm|promise)\s+(?:that\s+)?no\s+(?:\w+\s+){0,3}?(?:AI|LLMs?)\b[^.]{0,120}\b(?:were|was|has been|have been)\s+used\b",
        r"\bno\s+(?:AI|LLMs?|generative AI|GenAI)(?:[- ](?:generated|written|assisted|authored|created))?\s+"
        r"(?:code|contributions?|pull requests?|PRs?|patch(?:es)?|submissions|content|commits|changes)\b",
        r"\bno\s+(?:AI|LLMs?|generative AI)(?:\s*/\s*no\s+(?:AI|LLMs?))?\s+(?:for|in)\s+(?:\w+\s+){0,2}?"
        r"(?:code|contributions?|pull requests?|PRs?|patch(?:es)?|submissions|commits|changes)\b",
        r"\bzero[- ]tolerance\b",
        r"\brefrain from\b",
        r"\b(?:please\s+)?(?:do not|don't|never)\s+(?:\w+ly\s+)?(?:submit|send|open|contribute|create|make|file|propose|paste|push|commit)\b",
    )
]

# "AI and LLMs are forbidden", "The use of AI tools is prohibited": the
# subject is AI itself, so no word about code is needed.
SUBJECT_BAN = re.compile(
    r"^(?:the\s+)?(?:use\s+of\s+|using\s+)?(?:any(?:\s+and\s+all)?\s+|all\s+)?(?:generative\s+)?"
    r"(?:AI|A\.I\.|LLMs?|GenAI|large language models?|AI[- ](?:tools?|agents?|assistants?)|coding (?:agents?|assistants?))"
    r"(?:\s*(?:/|,|and|or|&)\s*(?:AI|LLMs?|GenAI|large language models?|generative AI|AI[- ](?:tools?|agents?)|"
    r"coding (?:agents?|assistants?)|machine learning))*"
    r"(?:\s+(?:tools?|assistants?|agents?|models?|systems?))?"
    r"(?:\s+(?:for|in|on|within|when contributing to)\s+(?:this|the|our)\s+(?:project|repository|repo|codebase))?\s+(?:is|are)\s+"
    r"(?:strictly\s+|completely\s+|absolutely\s+|explicitly\s+|expressly\s+)?"
    r"(?:not\s+(?:allowed|permitted|accepted|welcome|tolerated)|forbidden|prohibited|banned|disallowed)\b",
    re.I,
)
STRICT_NO_AI = re.compile(r"\bstrict(?:ly)?\s+no[- ](?:AI|LLMs?|generative AI)\b|^no\s+(?:AI|LLMs?)(?:\s*/\s*(?:AI|LLMs?))?\s*[.!]?$", re.I)

# A ban has to be about the work itself. "Do not use AI to talk to us" is a
# rule about conversation, not a ban on AI written code.
WORK = re.compile(
    r"\b(?:code|coded|coding|contribut\w*|pull requests?|PRs?|patch(?:es)?|commit(?:s|ted)?|"
    r"submissions?|changes|merge requests?|MRs?|content|(?:any|the|such|these|those|your|their|creative)\s+works?)\b",
    re.I,
)
CODE_WORK = re.compile(
    r"\b(?:code|coding|patch(?:es)?|commits?|changes|source|implementations?|content|contributions?|works?|"
    r"(?:pull requests?|PRs?|merge requests?|MRs?)(?!\s+(?:descriptions?|comments?|text|titles?|bodies|body|messages?)))\b",
    re.I,
)
# "In explaining your contribution, do not use AI to write comments" is about the talk.
TALK_FRAME = re.compile(r"\b(?:in |when |while )?(?:explaining|describing|discussing|presenting|talking about)\s+"
                        r"(?:your|the|a|this)\s+(?:contributions?|changes?|work|PRs?|pull requests?|patch(?:es)?)\b|"
                        r"\b(?:pull requests?|PRs?|merge requests?|MRs?|issues?)\s+(?:with|containing|that have)\s+(?:\S+\s+){0,3}?"
                        r"(?:descriptions?|comments?|titles?|messages?|text)\b|"
                        r"\bcode\s+(?:walkthroughs?|explanations?|summar(?:y|ies)|tours?|analys[ie]s)\b|"
                        r"\bcommit messages?(?:\s+bod(?:y|ies))?\b", re.I)


def code_work(s: str) -> bool:
    return bool(CODE_WORK.search(TALK_FRAME.sub(" ", s)))


DECLARATION = re.compile(r"\bI (?:declare|confirm|certify|affirm|attest)\b[^.]*\b(?:have|has|did|does|do) not\b", re.I)

# "All code must be written by a human" under an AI heading.
HUMAN_ONLY = re.compile(
    r"\b(?:all\s+)?(?:code|contributions?|patch(?:es)?|changes|commits?|submissions?|pull requests?|PRs?)\s+"
    r"(?:\w+\s+){0,3}?(?:must|should|has to|have to|needs? to|shall)\s+be\s+(?:\w+\s+){0,2}?"
    r"(?:written|authored|created|made|produced|coded)\s+(?:\w+\s+){0,2}?by\s+(?:a\s+|real\s+)*(?:humans?|people|persons?)\b",
    re.I,
)
TALK = re.compile(r"\b(?:descriptions?|messages?|comments?|issues?|discussions?|communication|conversations?|replies|reply|"
                  r"summar(?:y|ies)|explanations?|walkthroughs?|write-?ups?|"
                  r"titles?|reports?|questions?|answers?|chats?|forums?)\b", re.I)

REFERS_BACK = re.compile(r"\b(?:such|these|those|this kind|that kind)\b", re.I)
# Rules about AI text or art, not about code: "do not paste AI generated text
# into comments", "no AI-generated media".
NOT_CODE = re.compile(r"\b(?:text|prose|writing|wording|media|images?|art|artwork|illustrations?|assets?|audio|music|"
                      r"sprites?|textures?|3d models?|logos?|icons?|screenshots?|PNGs?|photos?|videos?|diagrams?)\b", re.I)
# "commit" alone is the verb and "source" alone is not code ("never commit a
# screenshot from any other source, such as an AI agent").
CODE_WORD = re.compile(r"\b(?:code|coding|patch(?:es)?|commits|changes?|implementation|programs?|software|source files?)\b", re.I)
# Under an AI heading "generated code" means code from AI tools.
GENERATED = re.compile(r"\b(?:generated|generative|machine[- ]generated|automated|auto-?generated)\b", re.I)
# Permission for one narrow use (test cases, translation, finding bugs) does
# not turn a ban into a policy that allows AI written code.
NARROW = re.compile(
    r"\b(?:test cases?|reproduc\w*|translat\w*|proofread\w*|spell(?:ing|check\w*)?|grammar|typos?|find(?:ing)? (?:bugs|issues)|"
    r"security (?:issues|bugs|reports)|research\w*|brainstorm\w*|autocomplet\w*|to understand|help(?:s)? (?:you )?understand|"
    r"for (?:code )?review|to review|reviewing|questions?|learn(?:ing)?)\b|"
    r"^if you are (?:someone|a|an)\b(?:\s+\w+){0,5}?\s+(?:familiar|trusted|maintainers?|core|regular|existing|experienced|long-?time)\b",
    re.I,
)

# Sentences that sound like a ban but say the opposite, or offer a choice.
NOT_A_BAN = re.compile(
    r"\b(?:no|not a|not any|don't have a|do not have a|doesn't have a|does not have a)\s+(?:hard\s+|strict\s+|blanket\s+|outright\s+)?"
    r"(?:rule|ban|prohibition|policy against)\b|"
    r"\bnot\s+(?:\w+ly\s+)?(?:prohibited|forbidden|banned|disallowed)\b|"
    r"\b(?:don't|do not|doesn't|does not|won't|will not)\s+(?:\w+ly\s+)?(?:ban|forbid|prohibit|disallow)\b|"
    r"\b(?:such an?|a|this|that|the|any)\s+(?:ban|prohibition)\s+would\b|\bwould(?: not|n't) work\b|"
    r"\b(?:isn't|is not|aren't|are not)\s+(?:against|opposed to)\b|"
    r"\bdid or did not\b|\bwhether or not\b|\bwhether (?:you|they) (?:did|used|use)\b|"
    r"\bor (?:I|you|we|they) (?:have\s+|has\s+)?(?:disclosed|declared|stated|noted|listed|described|marked|indicated)\b",
    re.I,
)
# Rules about how a ban is enforced, or about AI review bots, are not a ban on AI help.
ENFORCEMENT = re.compile(
    r"^[\W_]*(?:if|unless|when|where|should)\b[^,]*\b(?:not|n't|fails?|failing|violat\w*|ignor\w*|without|break\w*)\b|"
    r"^(?:before|please read|read)\b[^.]*\botherwise\b|"
    r"\b(?:violat\w*|in violation|(?:does|do|did)(?: not|n't) (?:follow|comply|respect|adhere)|not compl(?:y|iant)|"
    r"non-?complian\w*|ignor(?:e|es|ing) (?:this|the|our)|break(?:s|ing)? (?:this|the|these|our) (?:rules?|polic\w*))\b",
    re.I,
)
AI_REVIEW = re.compile(
    r"\b(?:AI|LLM|automated|bot)[- ](?:code[- ])?review\w*|\breview(?:ing)?\s+(?:tools?|bots?|agents?)\b|"
    r"\b(?:AI|LLM)[- ](?:powered|based)\s+(?:code\s+)?review", re.I)

# "partially or fully" widens a ban instead of narrowing it.
ANY_AMOUNT = re.compile(
    r"\b(?:partially or (?:fully|entirely|wholly|completely)|(?:fully|entirely|wholly|completely) or partially|"
    r"in whole or in part|in part or in whole|wholly or partly|in any (?:part|amount|form|way|capacity)|"
    r"including but not limited to|fully[- ]automated|completely automated)\b",
    re.I,
)
WIDENING = re.compile(r"\b(?:including|such as|e\.g\.?)\b[^,.;:)]*", re.I)
# A ban on misuse ("excessive use of misused AI", "don't mainly use AI") is a
# rule about how to use it, not a ban.
QUALIFIED = re.compile(
    r"\b(?:excessive\w*|misus\w*|abus\w*|low[- ]effort|low[- ]quality|low[- ]value|bad|poor|slop\w*|generic|"
    r"unreviewed|untested|unverified|undisclosed|blind(?:ly)?|spam\w*|purely|mainly|mostly|primarily|largely|"
    r"entirely|fully|completely|wholesale|solely|autonomous\w*|unsupervised|on (?:its|their) own|"
    r"by (?:themselves|itself|themself)|unless|except|other than|"
    r"co-?author\w*|trailers?|raw|unedited|verbatim|one[- ]shot\w*|good first issues?|"
    r"(?:AI|LLM|bot|agent)[- ]authored commits?|"
    r"without (?:\w+\s+)?(?:review|reviewing|testing|understanding|checking|disclos\w*|being reviewed|human|approval|oversight|"
    r"evaluation|verification|validation|care|thought|effort|context)|"
    r"you (?:can't|cannot) explain|too (?:big|large)|mass|out of the blue|unsolicited|"
    r"(?:that|which|who)\s+(?:\w+ly\s+)?(?:skip|skips|ignore|ignores|bypass\w*|fail|fails|lack|lacks|violate|violates|"
    r"break|breaks|don't|do not|doesn't|does not|aren't|are not|isn't|is not|haven't|have not|hasn't|has not|can't|cannot)"
    r"(?![^.]*\b(?:human|humans|yourself|by hand|manually|your own|person)\b)|"
    r"(?:doesn't|does not|don't|do not) (?:align|fit)|without (?:prior )?(?:context|alignment|discussion)|"
    r"whose\s+(?:\w+\s+){1,2}(?:cannot|can't|can not|don't|do not|doesn't|does not|aren't|are not)|"
    r"without (?:\w+\s+){0,3}(?:review|reviewing|testing|understanding|checking|intervention|oversight)|"
    r"(?:the\s+)?majority of|most of (?:the|your|its) code|lengthy|verbose|walls? of text|"
    r"and expect|vibe[- ]?cod\w*|auto[- ]?generated|pointing an? (?:\w+\s+)?tools? at|"
    r"(?:to|for)\s+(?:improve|pad|boost|build)\s+(?:a|your|their)\s+(?:CV|resume|r\u00e9sum\u00e9|GitHub profile|profile|portfolio)|"
    r"if you (?:have (?:any )?reason to )?(?:believe|suspect|think|know)|"
    r"(?:origin|source) (?:is|was) an? (?:AI |LLM )?(?:agent|tool|bot|scanner)|"
    r"(?:agents?|tools?|bots?)\s+(?:that|which)\s+(?:\w+ly\s+)?(?:scann\w*|scans?|crawl\w*|decided?|finds?|found)|"
    r"must not (?:\w+\s+)?(?:violate|infringe)\w*)\b|"
    r"\bfor (?:them|these|those)\s*[.!]?\s*$|"
    r"^[\W_]*(?:if|unless|when)\b[^,]*(?:\bcannot\b|\bcan't\b|\bnot\b|n't\b|\bunable\b)|"
    r"(?:n't|\bnot|\bnever)\s+(?:\w+\s+){0,2}?(?:reviewed|tested|understood|understand|checked|verified|read|explain|disclosed)\b",
    re.I,
)

# Telling us is optional, so it is not a disclosure rule.
OPTIONAL = re.compile(
    r"\b(?:feel free|optional\w*|no need|don't have to|do not have to|not required|not necessary|not mandatory|prefer|"
    r"(?:doesn't|does not|don't|do not|won't|will not) (?:need|require)|"
    r"^no\b[^.]{0,60}\b(?:is|are) (?:required|needed|necessary|mandatory)|"
    r"encourag\w*|appreciat\w*|if you (?:like|want|wish)|recommend\w*|ideally|preferably|"
    r"it(?:'s| is| would be) (?:helpful|nice|great|useful|appreciated)|we(?:'d| would) (?:like|love|appreciate)|"
    r"consider (?:disclosing|mentioning|noting|adding|stating))\b",
    re.I,
)

TRAILER = re.compile(r"\b(Assisted-by|Generated-by|Co-developed-by|AI-assisted|AI-Generated|Made-with|LLM-Assisted):", re.I)

# Clear disclosure rules count even in a sentence that only sits under an AI heading.
DISCLOSE_STRONG = re.compile(
    r"\b(?:disclos\w*|be transparent|transparen\w*|(?:assisted|generated|co-developed)-by|"
    r"(?:labell?ed|marked|flagged|tagged)\s+as\s+(?:AI|LLM|generated|assisted|machine)|"
    r"must\s+be\s+(?:clearly\s+)?(?:disclosed|labell?ed|marked|flagged|noted|stated|mentioned|declared|attributed|acknowledged))\b|"
    r"\bif\b[^,.]{0,80}\b(?:used|using|involved|helped|assisted)\b[^.]{0,20}?,?\s*(?:please\s+)?"
    r"(?:describe|explain|state|list|note|mention|say|write|specify|tell us|disclose|indicate|add|include|paste)\b|"
    r"\bpaste\s+(?:here\s+)?(?:the\s+)?(?:entire\s+|full\s+)?(?:AI\s+|LLM\s+|chat\s+)?(?:transcript|prompts?|conversation)\b|"
    r"\bAI\s+(?:disclaimer|disclosure|declaration|attestation)\b",
    re.I,
)
# Softer words count only when the sentence itself names AI.
DISCLOSE_WEAK = re.compile(
    r"\b(?:declare|declaration|mention (?:it|that|this|which|how|whether|if|any|what)|"
    r"say so|let us know|tell us|note (?:it|that|this|which)|"
    r"state (?:it|that|which|clearly|how|whether)|indicate (?:it|that|which|how|whether|if)|"
    r"percentage|percent|tick the box|check the box|label (?:it|your|the|them))\b|"
    r"\b(?:state|name|list|specify|mention|identify|note)\s+(?:the|which|what|any)\s+(?:\w+\s+)?(?:tools?|models?|assistants?|AI|LLMs?)\b|"
    r"\b(?:mention|state|note|say|indicate|describe|disclose|list|specify|highlight)\w*\s+(?:\w+\s+){0,6}?"
    r"(?:in|on)\s+(?:the|your|each|every)\s+(?:PR|pull request|merge request|commit|cover letter|changelog)s?\b",
    re.I,
)

CONDITIONS = re.compile(
    r"\b(?:own words|review(?:ed|ing)?|understand\w*|explain\w*|vet(?:ted)?|verif\w*|"
    r"validat\w*|responsib\w*|accountab\w*|human|tested|test it|test them|thoroughly|"
    r"read it|carefully|same standards?|same quality|welcome|allowed|permitted|by all means|"
    r"feel free|you may use|you can use|can use|may use|encourage\w*|pro-AI|requirements?|"
    r"must provide|evidence|justif\w*|until|unless|only if|stand behind|"
    r"acceptable|as long as|provided that|so long as)\b",
    re.I,
)

PERMIT = re.compile(
    r"\b(?:is|are|'re|'s)\s+(?:\w+\s+)?(?:allowed|permitted|welcome|welcomed|accepted|acceptable|fine|ok|okay)\b|"
    r"\b(?:you\s+)?(?:can|may)\s+(?:\w+\s+)?use\b|\b(?:feel free|welcome) to use\b|\bby all means\b|"
    r"\bwe (?:(?:can|may|will|do|gladly|happily)\s+)?(?:welcome|accept|allow|encourage|support|tolerate)\b|\bencourage[sd]?\b|\bpro-AI\b|\bthat's fine\b",
    re.I,
)
STRONG = re.compile(r"\b(?:must|required|requires?|shall|mandatory|have to|has to|need to|needs to|will be|are not|is not|do not|don't|never|always|only)\b", re.I)
NEGATED = re.compile(r"\b(?:not|never|no longer|n't|cannot|without)\b", re.I)

CONTEXT = re.compile(
    r"\b(?:contribut\w*|pull requests?|PRs?|patch(?:es)?|submi\w*|generated|tools?|"
    r"toolsets?|assist\w*|polic(?:y|ies)|disclos\w*|written|write|writing|authored|"
    r"agents?|co-?authors?|output|prompt\w*|code)\b",
    re.I,
)

# A heading starts an AI section only when it is about AI rules, like "Use of
# AI tools", "AI policy" or just "AI", not "Managing LLM models" or a file
# title like "Copilot instructions for X".
POLICY_HEADING = re.compile(
    r"\b(?:polic(?:y|ies)|contribut\w*|usage|use|uses|using|tools?|tooling|generated|generative|assist\w*|disclos\w*|"
    r"guidelines?|guidance|rules?|written|authored|covenant|statement|stance|slop|transparency|etiquette|"
    r"agreement|declaration|moratorium|human|on|about|regarding|and)\b",
    re.I,
)
AI_ONLY_HEADING = re.compile(r"^[\W_]*(?:" + r"(?:AI|A\.I\.|LLMs?|GenAI|generative AI|artificial intelligence|large language models?|"
                             r"machine learning|chat ?GPT|copilot|automated contributions?|bots?)" + r"[\W_]*(?:and|or|&|/)?[\W_]*)+$", re.I)
NEGATIVE_HEADING = re.compile(r"^\W*(?:don'?t|do not|avoid|never|please don'?t|not allowed|forbidden)\b", re.I)
AGENT_TITLE = re.compile(r"\b(?:instructions?|guide|guidance|context|notes|readme|tips)\s+for\b|\bfor\s+(?:AI\s+)?(?:agents?|copilot|claude|coding agents?)\b", re.I)
AGENT_POLICY_HEADING = re.compile(r"\b(?:polic(?:y|ies)|disclos\w*|contribut\w*|generated|attribution|co-?author\w*)\b", re.I)

# "ai-policy: disclose" written by a maintainer to make the rule machine readable.
DECLARED = re.compile(
    r"^\s*(?:<!--\s*)?[*_`]*ai[- _]?(?:contribution[- _]?)?policy[*_`]*\s*:\s*[*_`]*\s*"
    r"(no[- ]ai|forbid\w*|forbidden|disallow\w*|none-allowed|disclos\w*|allow\w*|welcome\w*)\b",
    re.I,
)
DECLARED_VALUE = {"no-ai": "forbids", "no ai": "forbids", "forbid": "forbids", "disallow": "forbids",
                  "disclos": "disclosure", "allow": "allowed", "welcome": "allowed"}

RST_CODE = {"code", "code-block", "sourcecode", "literalinclude", "highlight", "parsed-literal", "raw", "only", "toctree", "include"}
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
RST_UNDERLINE = re.compile(r"^\s*([=\-~^\"'`#*+])\1{2,}\s*$")
BULLET = re.compile(r"^\s*(?:>\s*)*(?:[-*+]\s+|\d+[.)]\s+)?(?:\[[ xX]\]\s*)?")
CHECKBOX = re.compile(r"^\s*(?:>\s*)*(?:[-*+]\s+|\d+[.)]\s+)?\[[ xX]\]")
ABBREVIATION = re.compile(r"\b(e\.g|i\.e|etc|vs|cf|approx|incl|resp|Mr|Mrs|Ms|Dr|St|Jr|No|Fig|Sec)\.", re.I)
DOT = "\u2024"
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[*_`])")
LIST_START = re.compile(r"^\s*(?:>\s*)*(?:[-*+]\s+|\d+[.)]\s+|\|)")
# Bold or italic words: "do **not** accept" reads as "do not accept".
EMPHASIS = re.compile(r"(\*\*|__|\*|(?<![\w_])_)(?=\S)(.+?)(?<=\S)\1(?![\w_])")
MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
RST_LINK = re.compile(r"`([^`<]+?)\s*<[^>]+>`_+")


@dataclass
class Evidence:
    file: str
    line: int
    text: str
    signal: str
    url: Optional[str] = None
    curated: bool = False
    checkbox: bool = False
    permits: bool = False
    declared: bool = False
    agent_ban: bool = False  # the line says AI agents may not open pull requests

    def to_dict(self) -> dict:
        data = {"file": self.file, "line": self.line, "text": self.text, "signal": self.signal, "url": self.url}
        if self.agent_ban:
            data["agent_ban"] = True
        if self.curated:
            data["curated"] = True
        if self.declared:
            data["declared"] = True
        return data


@dataclass
class Policy:
    verdict: str
    evidence: List[Evidence] = field(default_factory=list)
    files_checked: List[str] = field(default_factory=list)
    closed: Optional[Evidence] = None
    mixed: bool = False
    agent_prs: Optional[Evidence] = None  # AI agents may not open pull requests here

    @property
    def title(self) -> str:
        return VERDICTS[self.verdict][0]

    @property
    def meaning(self) -> str:
        return VERDICTS[self.verdict][1]

    @property
    def exit_code(self) -> int:
        return VERDICTS[self.verdict][2]

    def to_dict(self) -> dict:
        data = {
            "verdict": self.verdict,
            "title": self.title,
            "meaning": self.meaning,
            "advice": advice(self),
            "evidence": [e.to_dict() for e in self.evidence],
            "files_checked": list(self.files_checked),
        }
        if self.closed:
            data["closed"] = self.closed.to_dict()
        if self.mixed:
            data["mixed"] = True
        if self.agent_prs:
            data["agent_prs"] = self.agent_prs.to_dict()
        return data


def mentions_ai(text: str) -> bool:
    """True when the text talks about AI tools (not about mob AI in a game)."""
    cleaned = GAME_AI.sub(" ", text)
    return bool(AI_UPPER.search(cleaned) or AI_WORDS.search(cleaned))


def about_authoring(text: str) -> bool:
    """True when AI is named as a way of making the work, not as a feature."""
    cleaned = GAME_AI.sub(" ", text)
    return any(p.search(cleaned) for p in AUTHORING)


def _clean(line: str) -> str:
    line = re.sub(r"<!--|--!?>", " ", line)
    line = BULLET.sub("", line, count=1)
    line = MD_LINK.sub(r"\1", line)
    line = RST_LINK.sub(r"\1", line)
    line = re.sub(r"<[^>\n]{1,200}>", " ", line)  # inline HTML tags
    line = EMPHASIS.sub(r"\2", line)
    line = line.replace("`", "")
    return line.strip().strip("*_").strip()


def _paragraphs(text: str) -> Iterable[Tuple[List[Tuple[int, str]], Optional[int], Optional[str]]]:
    """Group wrapped lines into paragraphs.

    Yields (lines, heading level, heading text). For a heading, lines is a
    single entry and the level is set. Lines inside code blocks are skipped.
    Markdown (# and underlined) and reStructuredText headings are understood.
    """
    lines = text.splitlines()
    block: List[Tuple[int, str]] = []
    in_code = False
    in_rst_code = False
    rst_levels: List[str] = []
    i = 0
    while i < len(lines):
        number, raw = i + 1, lines[i]
        stripped = raw.strip()
        if stripped.startswith(("```", "~~~")):
            in_code = not in_code
            if block:
                yield block, None, None
                block = []
            i += 1
            continue
        if in_code:
            i += 1
            continue
        if in_rst_code:
            # a reStructuredText literal block: indented lines after "::"
            if not stripped or raw[:1] in (" ", "\t"):
                i += 1
                continue
            in_rst_code = False
        if stripped.startswith(".. "):
            # reStructuredText: skip code blocks and comments, keep the text of notes
            if block:
                yield block, None, None
                block = []
            directive = re.match(r"\.\.\s+([\w-]+)::", stripped)
            if not directive or directive.group(1).lower() in RST_CODE:
                in_rst_code = not stripped.startswith(".. _")
            i += 1
            continue
        if RST_UNDERLINE.match(raw) and not raw.lstrip().startswith(("- ", "* ")):
            if block:
                yield block, None, None
                block = []
            i += 1
            continue
        heading = HEADING.match(raw)
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        underline = None
        if stripped and not LIST_START.match(raw) and not block and len(stripped) < 120 and RST_UNDERLINE.match(nxt):
            mark = nxt.strip()
            if len(mark) >= len(stripped) - 2 or (mark[0] in "=-" and not nxt.startswith(" ")):
                underline = mark[0]
        if heading or underline:
            if block:
                yield block, None, None
                block = []
            if heading:
                level = len(stripped) - len(stripped.lstrip("#"))
                title = heading.group(1)
                i += 1
            else:
                if underline not in rst_levels:
                    rst_levels.append(underline)
                level = rst_levels.index(underline) + 1
                title = stripped
                i += 2
            yield [(number, title)], level, title
            continue
        if not stripped or LIST_START.match(raw):
            if block:
                yield block, None, None
                block = []
            if not stripped:
                i += 1
                continue
        block.append((number, raw))
        if stripped.endswith("::"):
            in_rst_code = True
            yield block, None, None
            block = []
        i += 1
    if block:
        yield block, None, None


STRICT_HEADING = re.compile(
    r"\b(?:polic(?:y|ies)|disclos\w*|contribut\w*|generated|generative|usage|use of|using|assisted|assistance|slop|"
    r"covenant|statement|stance|rules|guidelines|moratorium|no[- ](?:AI|LLMs?))\b",
    re.I,
)


def _ai_heading(title: str, mode: str = "normal") -> bool:
    """Is this heading the start of a section about AI rules?

    ``mode`` is "normal" for contribution guides, "agent" for files written
    for coding agents and "readme" for README files, where only clear policy
    headings count.
    """
    title = _clean(title)
    if not mentions_ai(title) or AGENT_TITLE.search(title):
        return False
    if mode == "agent":
        return bool(AGENT_POLICY_HEADING.search(title))
    if mode == "readme":
        return bool(STRICT_HEADING.search(title))
    return bool(AI_ONLY_HEADING.match(title) or POLICY_HEADING.search(title))


@dataclass
class Sentence:
    line: int
    text: str
    ai_section: bool
    section: str
    checkbox: bool
    heading: bool
    under: str = ""  # the nearest heading of any kind


def sentences(text: str, mode: str = "normal") -> Iterable[Sentence]:
    """Every sentence with its line number and the AI section it sits in.

    List items under a "Don't" heading are read as "Do not ...".
    """
    ai_section = False
    section_title = ""
    heading_level = 0
    negative = False
    under = ""
    for block, level, title in _paragraphs(text):
        if level is not None:
            title = title or ""
            under = _clean(title)
            if _ai_heading(title, mode) and not (mode == "agent" and level <= 1):
                ai_section, heading_level, section_title = True, level, title
            elif ai_section and level <= heading_level:
                ai_section, section_title = False, ""
            negative = bool(NEGATIVE_HEADING.match(_clean(title)))
            yield Sentence(block[0][0], _clean(title), ai_section, section_title, False, True, under)
            continue
        joined = ""
        starts: List[Tuple[int, int]] = []  # (offset in joined text, line number)
        for number, raw in block:
            piece = _clean(raw)
            if not piece:
                continue
            if joined:
                joined += " "
            starts.append((len(joined), number))
            joined += piece
        is_box = bool(CHECKBOX.match(block[0][1]))
        joined = ABBREVIATION.sub(lambda m: m.group(1).replace(".", DOT) + DOT, joined)
        offset = 0
        for part in SENTENCE_END.split(joined):
            position = joined.find(part, offset)
            offset = position + len(part) if position >= 0 else offset
            line = starts[0][1] if starts else 0
            for begin, number in starts:
                if begin <= max(position, 0):
                    line = number
            part = part.strip().replace(DOT, ".")
            if part:
                if negative and LIST_START.match(block[0][1]):
                    part = "Do not " + part.lstrip(". …").lstrip()
                yield Sentence(line, part, ai_section, section_title, is_box, False, under)


# "updates must work across all of the coding agents we support" is about the product.
SUPPORTED = re.compile(r"\b(?:agents?|models?|LLMs?|providers?|assistants?|harness\w*|clients?)\s+(?:that\s+)?"
                       r"(?:we|this project|it)\s+(?:support|supports|integrate|integrates|target|targets)\b", re.I)
# "AI-assisted pull requests are welcome, but ..." is a permission with conditions.
WELCOME_BUT = re.compile(r"^[^.]*?\b(?:are|is)\s+(?:\w+\s+)?(?:welcome|allowed|permitted|fine|accepted|ok|okay)\b[^.]*?\bbut\b", re.I)


# "PRs opened by AI agents are not accepted", "Do not let an agent submit PRs on
# your behalf": the project wants a person to open the pull request. That is a
# rule for agents, not a ban on AI help, and the hook enforces it.
AGENT_SUBMIT = re.compile(
    r"\b(?:PRs?|pull requests?|merge requests?|issues?(?: reports?)?|contributions?|submissions?)\s+(?:\w+\s+){0,3}?"
    r"(?:opened|submitted|created|filed|sent|made|posted|authored or submitted|created and submitted)\s+"
    r"(?:directly\s+|autonomously\s+)?by\s+(?:an?\s+)?(?:autonomous\s+)?(?:AI\s+|LLM\s+|coding\s+)?(?:agents?|bots?)\b|"
    r"\b(?:AI|LLM|coding|autonomous)\s+(?:AI\s+)?(?:agents?|models?|bots?)\s+(?:may|must|should|can|will|shall)\s*(?:not|n't)\s+"
    r"(?:\w+\s+){0,2}?(?:open|submit|create|file|send|interact)\b|"
    r"\b(?:do not|don't|never)\s+(?:use|let|allow|have)\s+(?:an?\s+|your\s+)?(?:AI\s+|LLM\s+|coding\s+)?(?:agents?|bots?)\s+"
    r"(?:to\s+)?(?:open|submit|create|file|send)\b|"
    r"\bif you are an? (?:AI\s+|LLM\s+|coding\s+)?(?:agent|assistant|model|bot)\b[^.]{0,40}?\b(?:do not|don't|never|must not)\s+"
    r"(?:\w+\s+){0,2}?(?:open|submit|create|file|send)\b|"
    r"\b(?:submit|open|create|file|send)\w*\b[^.]{0,80}\bon (?:the user's|your|their|a human's|someone's) behalf\b|"
    r"\bon behalf of (?:the|a|your) (?:user|human|person)\b",
    re.I,
)


def _forbids(s: str, ai_section: bool, section: str) -> bool:
    talks = mentions_ai(s)
    if SUPPORTED.search(s):
        return False
    first = WELCOME_BUT.match(s)
    if first and not NEGATED.search(first.group(0).rsplit(" but", 1)[0]):
        return False
    if SUBJECT_BAN.search(s) or (STRICT_NO_AI.search(s) and (talks or ai_section)):
        return True
    if NOT_A_BAN.search(s) or ENFORCEMENT.search(s) or AI_REVIEW.search(s):
        return False
    if ai_section and HUMAN_ONLY.search(s) and not TALK.search(s):
        return True
    about_ai = about_authoring(s) or (ai_section and (talks or bool(REFERS_BACK.search(s) or GENERATED.search(s))))
    if not about_ai:
        return False
    if TALK.search(s) and not code_work(s):
        return False  # a rule about issues, comments or descriptions, not about the code
    if NOT_CODE.search(s) and not CODE_WORD.search(TALK_FRAME.sub(" ", s)):
        return False  # a rule about AI text or art
    work = WORK.search(s) or DECLARATION.search(s) or (ai_section and WORK.search(section or ""))
    return bool(work) and any(p.search(s) for p in FORBID)


QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u00a0": " "})


NO_BAN = re.compile(r"\b(?:does not|doesn't|do not|don't|will not|won't)\s+(?:\w+ly\s+)?(?:ban|prohibit|forbid|disallow)\b|"
                    r"\bnot\s+(?:\w+ly\s+)?(?:prohibited|forbidden|banned|disallowed)\b", re.I)


def signal_of(sentence: str, ai_section: bool, section: str = "") -> Optional[str]:
    """The strongest signal in one sentence: forbids, disclosure, allowed, unclear or None."""
    sentence = EMPHASIS.sub(r"\2", sentence.translate(QUOTES))
    talks = mentions_ai(sentence)
    if not talks and not ai_section:
        return None
    if _forbids(sentence, ai_section, section):
        narrowed = QUALIFIED.search(WIDENING.sub(" ", ANY_AMOUNT.sub(" ", sentence)))
        return "allowed" if narrowed else "forbids"
    if NO_BAN.search(sentence) and (about_authoring(sentence) or ai_section):
        return "allowed"  # "This project does not ban the use of AI assistants"
    if not (about_authoring(sentence) or ai_section):
        return None
    if not OPTIONAL.search(sentence) and (
        DISCLOSE_STRONG.search(sentence) or TRAILER.search(sentence) or (talks and DISCLOSE_WEAK.search(sentence))
    ):
        return "disclosure"
    if not talks and not REFERS_BACK.search(sentence) and not STRONG.search(sentence):
        return None  # under an AI heading, but the sentence says nothing about AI
    if CONDITIONS.search(sentence) or permission_clause(sentence):
        return "allowed"
    if talks and (CONTEXT.search(sentence) or ai_section):
        return "unclear"
    return None


# Product names inside AI tools' own repositories ("how to use Gemini CLI" in
# the Gemini CLI repo) are not about how contributions are made.
PRODUCT_WORDS = {"gemini", "claude", "codex", "copilot", "openai", "chatgpt", "cursor", "ollama", "llama", "gpt", "anthropic",
                 "mistral", "grok", "windsurf", "cline", "aider", "goose", "langchain", "autogpt"}


PRODUCT_FAMILY = {"openai": ("openai", "chatgpt", "gpt", "codex"), "anthropic": ("claude", "anthropic"),
                  "anthropics": ("claude", "anthropic")}


def self_names(repo: Optional[str]) -> Optional["re.Pattern[str]"]:
    if not repo:
        return None
    tokens = set(re.split(r"[^a-z0-9]+", repo.lower()))
    words = {w for w in tokens if w in PRODUCT_WORDS}
    for owner_word, family in PRODUCT_FAMILY.items():
        if owner_word in tokens:
            words |= set(family)
    if not words:
        return None
    names = "|".join(sorted(re.escape(w) for w in words))
    return re.compile(r"\b(?:" + names + r")(?:[- ](?:cli|code|api|sdk|app|agent|desktop|python|node|js))?\b", re.I)


def _link(url: Optional[str], number: int, text: str = "") -> Optional[str]:
    if not url:
        return None
    if "/blob/" in url or "/src/branch/" in url:
        if re.search(r"\.(?:md|markdown|mdx|rst|adoc|asciidoc|org)$", url.split("?")[0], re.I):
            url += "?plain=1"
        return f"{url}#L{number}" if number else url
    if text and url.startswith("http") and "#" not in url:
        words = re.sub(r"[^\w\s'-]", " ", text).split()[:8]
        if len(words) >= 3:
            return url + "#:~:text=" + urllib.parse.quote(" ".join(words))
    return url


def _shorten(text: str, limit: int = 280) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# "That is fine." / "Using them is welcome." after a sentence about AI tools.
BACK_REFERENCE = re.compile(r"^[\W_]*(?:it|this|that|these|those|such|doing so|using (?:it|them|these|those|such))\b", re.I)


def permission_clause(text: str) -> str:
    """The sentence up to the end of the clause that permits AI help, or "".

    Conditions come before the permission ("If you use an LLM to translate,
    that is fine"), so they are kept; only what follows is cut. "We tolerate
    AI tools for code, which will not help you learn" gives "We tolerate AI
    tools for code"; "We do not, in general, accept AI code", "AI code is not
    welcome" and "English is encouraged" (not about AI) give nothing.
    """
    for m in PERMIT.finditer(text):
        ends = [i for i in (text.find(c, m.end()) for c in ",;:") if i != -1]
        head = text[:min(ends) if ends else len(text)]
        if NEGATED.search(head):
            continue
        if mentions_ai(head) or about_authoring(head) or BACK_REFERENCE.search(head):
            return head
    return ""


# ", which will not help you learn" comments on the permission; ", but only
# for translation" limits it.
ASIDE = re.compile(r"^[\s,;:]*(?:which|as it|as this|since|because)\b", re.I)


def permits_writing(sentence: str) -> bool:
    """The sentence permits AI help with the contribution, not just one narrow use."""
    head = permission_clause(sentence)
    if not head:
        return False
    rest = sentence[len(head):]
    scope = head if ASIDE.match(rest) else sentence
    return not NARROW.search(scope) and not (TALK.search(sentence) and not code_work(sentence))


LABEL_ONLY = re.compile(r"^[\w ./&()'-]{1,40}:$")


def scan_text(path: str, text: str, url: Optional[str] = None, repo: Optional[str] = None) -> List[Evidence]:
    """Find every sentence in one file that says something about AI help."""
    found: List[Evidence] = []
    kind = file_kind(path)
    mode = "agent" if kind == "agents" else "readme" if kind == "readme" else "normal"
    own = self_names(repo)
    for raw_number, raw in enumerate((text or "").splitlines(), start=1):
        m = DECLARED.match(raw)
        if m:
            value = m.group(1).lower()
            verdict = next((v for k, v in DECLARED_VALUE.items() if value.startswith(k)), None)
            if verdict:
                found.append(Evidence(path, raw_number, _shorten(_clean(raw)), verdict, _link(url, raw_number), declared=True))
    for s in sentences(text or "", mode):
        if own and s.ai_section and not mentions_ai(own.sub(" ", s.section)):
            s = dataclasses.replace(s, ai_section=False, section="")  # "Using Codex" in the Codex repo
        contributing = mode == "readme" and bool(CONTRIBUTING_HEADING.search(s.under))
        if mode == "readme" and not (s.ai_section or contributing):
            continue  # a README counts only in its AI rules or its contributing section
        plain = (own.sub(" ", s.text) if own else s.text).translate(QUOTES)
        signal = signal_of(plain, s.ai_section, s.section)
        if not signal and kind == "agents" and AGENT_SUBMIT.search(plain) and any(p.search(plain) for p in FORBID):
            signal = "forbids"  # in a file written for agents, "do not open PRs on the user's behalf" is about them
        if not signal:
            continue
        agent_ban = False
        if signal in ("forbids", "allowed") and AGENT_SUBMIT.search(WIDENING.sub(" ", ANY_AMOUNT.sub(" ", EMPHASIS.sub(r"\2", plain)))):
            agent_ban = signal == "forbids"  # a narrowed rule ("for beginner issues") is not a general one
            signal = "allowed"
        if mode == "readme" and not s.ai_section and signal not in ("forbids", "disclosure") and not agent_ban:
            continue  # in a contributing section only clear rules count
        if kind == "agents" and signal in ("allowed", "unclear") and not s.ai_section and not agent_ban:
            continue  # everything in an agent file talks to an AI; only rules count
        if (s.heading or LABEL_ONLY.match(s.text)) and (signal == "unclear" or (signal != "forbids" and not mentions_ai(plain))):
            continue  # a heading such as "AI policy" or a label such as "Disclosure:" is not a rule by itself
        permits = (
            signal in ("allowed", "disclosure")
            and (about_authoring(plain) or s.ai_section)
            and permits_writing(plain)
        )
        found.append(
            Evidence(path, s.line, _shorten(s.text), signal, _link(url, s.line, s.text), checkbox=s.checkbox, permits=permits,
                     agent_ban=agent_ban)
        )
    return found


# A project that says it takes no code from outside at all. Conditional rules
# ("no pull requests without an issue") must not match, so the sentence has to
# end right after the noun.
CLOSED = [
    re.compile(
        r"\b(?:do|does|will|can|are|is)(?: not|n'?t)\s+(?:currently\s+)?(?:accept(?:ing)?|take|taking|merge|merging)\s+"
        r"(?:any\s+)?(?:external|outside|third[- ]party|community|unsolicited|public)?\s*(?:code\s+)?"
        r"(?:contributions|pull requests|PRs|patches)"
        r"(?:\s+(?:or|and)\s+(?:code\s+)?(?:contributions|pull requests|PRs|patches))?"
        r"(?=\s*(?:[.!;]|\*\*|$|,?\s+(?:at this time|at the moment|right now|currently)\b))",
        re.I,
    ),
    re.compile(r"\b(?:code\s+)?contributions\s+(?:are|is)\s+(?:by|on an?)\s+invitation[- ]only\b", re.I),
    re.compile(r"\bwe (?:only )?accept (?:code |external )?(?:PRs|pull requests|contributions|patches) only (?:when|if) "
               r"(?:we|a maintainer|maintainers|the team) (?:have |has )?(?:explicitly |specifically )?(?:requested|asked|invited)", re.I),
]
# "Issues without a milestone are not accepting PRs" is a condition, and
# "its guide says it is not accepting contributions" is about someone else.
CLOSED_NOT = re.compile(r"\b(?:without|unless|except|if|which|who|whose|stating|states|stated|says|said|describ\w*)\b|^its\b", re.I)


def closed_to_outside(files: Dict[str, str], urls: Optional[Dict[str, str]] = None) -> Optional[Evidence]:
    """The first sentence saying the project takes no outside code at all, if any."""
    urls = urls or {}
    for path in sorted(files):
        if file_kind(path) == "agents":
            continue
        for s in sentences(files[path] or ""):
            if mentions_ai(s.text):
                continue
            if any(p.search(s.text) for p in CLOSED) and not CLOSED_NOT.search(s.text):
                return Evidence(path, s.line, _shorten(s.text), "closed", _link(urls.get(path), s.line, s.text))
    return None


def classify(files: Dict[str, str], urls: Optional[Dict[str, str]] = None, curated: Sequence["Curated"] = (),
             repo: Optional[str] = None) -> Policy:
    """Classify a project from its policy files.

    ``files`` maps a path (or a URL for pages outside the repo) to its text.
    ``urls`` optionally maps the same keys to a link a person can open.
    ``curated`` holds project wide policies that live outside the repo.
    """
    urls = urls or {}
    evidence: List[Evidence] = []
    for entry in curated:
        for quote in entry.quotes:
            evidence.append(Evidence(f"{entry.project} policy", 0, quote, entry.verdict, _link(entry.url, 0, quote), curated=True))
    agent_files: List[str] = []
    for path, text in files.items():
        name = path.rsplit("/", 1)[-1]
        if AGENT_FILES.match(name):
            agent_files.append(path)
        evidence.extend(scan_text(path, text or "", urls.get(path), repo))
    for path in agent_files:
        evidence.append(Evidence(path, 0, f"{path} gives instructions to coding agents", "agents", urls.get(path)))

    verdict = "none"
    declared = [e for e in evidence if e.declared]
    present = {e.signal for e in (declared or evidence)}
    for candidate in ORDER[:-1]:
        if candidate in present:
            verdict = candidate
            break

    mixed = False
    if verdict == "forbids" and not declared and not any(e.curated and e.signal == "forbids" for e in evidence):
        bans = [e for e in evidence if e.signal == "forbids"]
        # A rule file that bans one kind of AI use and allows another is a
        # policy with limits, not a ban: "AI written PRs are closed, AI
        # assisted ones are welcome if you say so".
        permits = [e for e in evidence if e.permits and file_kind(e.file) != "agents"]
        # A ban that only appears in a file for coding agents, next to a
        # contribution guide that says how to disclose AI help, is a rule for
        # agents: the guide for people is what counts.
        if all(file_kind(b.file) == "agents" for b in bans):
            permits += [e for e in evidence if e.signal == "disclosure" and not e.checkbox and not e.curated
                        and file_kind(e.file) not in ("agents", "template")]
        # A pull request template that offers "I did not use AI" next to "I
        # used AI and say how" asks you to pick one: that is disclosure.
        box_files = {e.file for e in bans if e.checkbox or file_kind(e.file) == "template"}
        only_boxes = all(e.checkbox or file_kind(e.file) == "template" for e in bans)
        box_alternative = only_boxes and any(_other_ai_box(files.get(f) or "", f) for f in box_files)
        if permits or box_alternative:
            mixed = True
            if box_alternative or any(e.signal == "disclosure" for e in evidence):
                verdict = "disclosure"
            else:
                verdict = "allowed"

    rank = {name: i for i, name in enumerate(ORDER)}
    evidence.sort(key=lambda e: (not e.declared, rank[e.signal], not e.curated, not STRONG.search(e.text),
                                 len(e.text.split()) < 6, file_kind(e.file) == "agents", e.file, e.line))
    unique: List[Evidence] = []
    seen = set()
    for e in evidence:
        key = (e.file, e.line, e.signal, e.text)
        if key not in seen:
            seen.add(key)
            unique.append(e)
    checked = sorted(files) + [c.url for c in curated if c.url not in files]
    agent_prs = next((e for e in unique if e.agent_ban), None)
    shown = unique[:12]
    if agent_prs and agent_prs not in shown:
        shown.append(agent_prs)
    return Policy(verdict, shown, checked, closed_to_outside(files, urls), mixed, agent_prs)


CONTRIBUTING_HEADING = re.compile(r"\b(?:contribut\w*|pull requests?|patches|submitting|hacking)\b", re.I)
USED_AI = re.compile(r"\b(?:I|we)\s+(?:have\s+)?used\b|\b(?:was|were|has been|have been)\s+used\b|"
                     r"\bAI[- ](?:assisted|generated)\b|\byes\b", re.I)


def _other_ai_box(text: str, path: str) -> bool:
    """True when a template offers another answer about AI next to "I did not use AI"."""
    mode = "agent" if file_kind(path) == "agents" else "normal"
    template = file_kind(path) == "template"
    return any(
        (s.checkbox or (template and USED_AI.search(s.text)))
        and mentions_ai(s.text) and signal_of(s.text, s.ai_section, s.section) != "forbids"
        for s in sentences(text, mode)
    )


# ---------------------------------------------------------------------------
# What to do
# ---------------------------------------------------------------------------

def advice(policy: Policy) -> List[str]:
    """Plain steps for a contributor (or an agent) from the verdict and the quoted lines."""
    text = " ".join(e.text for e in policy.evidence)
    files = " ".join(e.file.lower() for e in policy.evidence)
    steps: List[str] = []
    v = policy.verdict
    if policy.closed:
        steps.append("This project does not take outside pull requests at all. Open an issue or a discussion instead.")
    if v == "forbids":
        steps.append("Do not open an AI-assisted pull request here. Write the change yourself, or open an issue that describes the problem.")
        if re.search(r"\b(?:closed|rejected|ignored|refused)\b", text, re.I):
            steps.append("The project says AI pull requests are closed or rejected.")
        if re.search(r"\bbann?(?:ed|s)?\b|\bblock(?:ed)?\b", text, re.I):
            steps.append("Breaking this rule can get you banned or blocked from the project.")
    if v == "disclosure":
        steps.append("Say that you used AI, which tool, and what it did, in the pull request description.")
        if "pull_request_template" in files or any(e.checkbox for e in policy.evidence):
            steps.append("Fill in the AI disclosure part of the pull request template (do not delete it).")
        trailer = TRAILER.search(text)
        if trailer:
            steps.append(f"Add a \"{trailer.group(1)}:\" trailer to your commit messages, in the format the quoted line shows.")
        elif re.search(r"\b(?:in|to|into)\s+(?:the|your|each|every)\s+commit (?:message|metadata|trailer)s?\b", text, re.I):
            steps.append("Record the AI use in the commit message, as the quoted line asks.")
        if re.search(r"\blabel\b", text, re.I):
            steps.append("Add the label the project asks for to your pull request.")
    if policy.mixed:
        steps.append("Some AI use is banned here (see the quoted lines). Stay inside what the policy allows.")
    if policy.agent_prs:
        steps.append("AI agents may not open the pull request or post for you here: a person has to do it.")
    if v in ("disclosure", "allowed"):
        steps.append("Review, test and understand every line before you submit. You answer for the change, not the tool.")
    if re.search(r"\bown words\b|\bproxy\b|\bcommunicat\w*\b", text, re.I):
        steps.append("Write the pull request description and your replies yourself, not with AI.")
    if re.search(r"co-?authored-by|co-?authors?", text, re.I):
        steps.append("Check the quoted rule about Co-authored-by lines before you add an AI tool as co-author.")
    if v == "agents":
        names = sorted({e.file for e in policy.evidence if e.signal == "agents"})
        steps.append(f"Read {', '.join(names) or 'the agent instructions'} and follow them while you work.")
        steps.append("No disclosure rule was found, but saying you used AI in the pull request is still good manners.")
    if v == "unclear":
        steps.append("Read the quoted lines and the contribution guide yourself before you open a pull request.")
    if v == "none":
        steps.append("Follow the normal contribution guide. If you used AI, saying so in the pull request is still good manners.")
    if any(e.curated for e in policy.evidence):
        steps.append("A project wide policy applies; open its link for the full text.")
    return steps


# ---------------------------------------------------------------------------
# Project wide policies that do not live in the repository
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Curated:
    project: str
    verdict: str
    url: str
    quotes: Tuple[str, ...]
    repos: Tuple[str, ...]  # owner/name patterns on GitHub
    checked: str = "2026-12-21"


# Every quote is copied from the project's own page. scripts/check_curated.py
# downloads each page again and confirms every quote is still there.
CURATED: Tuple[Curated, ...] = (
    Curated(
        "Gentoo", "forbids", "https://wiki.gentoo.org/wiki/Project:Council/AI_policy",
        ("It is expressly forbidden to contribute to Gentoo any content that has been created with the "
         "assistance of Natural Language Processing artificial intelligence tools.",),
        ("gentoo/*",),
    ),
    Curated(
        "NetBSD", "forbids", "https://www.netbsd.org/developers/commit-guidelines.html",
        ("Code generated by a large language model or similar technology, such as GitHub/Microsoft's "
         "Copilot, OpenAI's ChatGPT, or Facebook/Meta's Code Llama, is presumed to be tainted code, and "
         "must not be committed without prior written approval by core.",),
        ("netbsd/*", "NetBSD/*"),
    ),
    Curated(
        "Zig", "forbids", "https://ziglang.org/code-of-conduct/",
        ("No LLM-generated content, whether it be code or prose.",),
        ("ziglang/*",),
    ),
    Curated(
        "LLVM", "disclosure", "https://llvm.org/docs/AIToolPolicy.html",
        ("AI usage must be disclosed (in the PR description for AI-assisted PRs, or next to AI-assisted text).",),
        ("llvm/llvm-project",),
    ),
    Curated(
        "Linux kernel", "disclosure", "https://docs.kernel.org/process/generated-content.html",
        ("Second, when making a contribution, be transparent about the origin of content in cover letters "
         "and changelogs.",),
        ("torvalds/linux",),
    ),
    Curated(
        "OpenStack (OpenInfra Foundation)", "disclosure", "https://openinfra.org/legal/ai-policy/",
        ("Material AI use is disclosed. When AI tools materially shape a contribution, that fact is recorded "
         "in the commit metadata using a machine-readable label, so the origin of the work can be understood "
         "later if questions arise.",),
        ("openstack/*",),
    ),
    Curated(
        "Apache Software Foundation", "allowed", "https://www.apache.org/legal/generative-tooling.html",
        ("Given the above, code generated in whole or in part using AI can be contributed if the contributor ensures that:",),
        ("apache/*",),
    ),
    Curated(
        "curl", "allowed", "https://curl.se/dev/contribute.html",
        ("We can accept code written with the help of AI into the project, but the code must still follow "
         "coding standards, be written clearly, be documented, feature test cases and adhere to all the "
         "normal requirements we have.",),
        ("curl/curl",),
    ),
    Curated(
        "Firefox (Mozilla)", "allowed", "https://source.firefox.dev/docs/contributing/ai-coding.html",
        ("AI-assisted contributions must meet the same standards of correctness, security, and "
         "maintainability as any other patch.",),
        ("mozilla-firefox/firefox",),
    ),
)


def curated_for(repo: str) -> List[Curated]:
    low = repo.lower()
    return [c for c in CURATED if any(fnmatch(low, p.lower()) for p in c.repos)]


# ---------------------------------------------------------------------------
# GitHub access
# ---------------------------------------------------------------------------

class CheckError(Exception):
    pass


def find_token(explicit: Optional[str] = None) -> Optional[str]:
    """A token from the argument, GITHUB_TOKEN, GH_TOKEN or the gh CLI. None is fine."""
    for value in (explicit, os.environ.get("GITHUB_TOKEN"), os.environ.get("GH_TOKEN")):
        if value and value.strip():
            return value.strip()
    gh = shutil.which("gh")
    if gh and os.environ.get("AI_POLICY_NO_GH") != "1":
        try:
            out = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    return None


REPO_PATTERNS = [
    re.compile(r"^(?:https?://)?(?:www\.)?github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?(?:[/?#].*)?$", re.I),
    re.compile(r"^git@github\.com:([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", re.I),
    re.compile(r"^([\w.-]+)/([\w.-]+?)(?:\.git)?$"),
]


def parse_repo(text: str) -> Tuple[str, str]:
    """owner/name from "owner/name", a GitHub URL or a git remote."""
    value = (text or "").strip()
    for pattern in REPO_PATTERNS:
        m = pattern.match(value)
        if m:
            owner, name = m.group(1), m.group(2)
            if owner and name and owner not in (".", "..") and name not in (".", ".."):
                return owner, name
    raise CheckError(f"not a GitHub repository: {text!r} (use owner/repo or a github.com URL)")


class GitHub:
    """Small GitHub client: REST without a token, GraphQL with one, files from raw.githubusercontent.com."""

    def __init__(self, token: Optional[str] = None, timeout: int = 30, sleep: Callable[[float], None] = time.sleep,
                 raw_auth: bool = False):
        self.token = token
        self.raw_auth = raw_auth  # send the token to raw.githubusercontent.com too (higher limit, used by the index)
        self.timeout = timeout
        self.sleep = sleep
        self.api_calls = 0
        self.raw_calls = 0
        self.remaining: Optional[int] = None
        self.reset_at: Optional[str] = None

    def _open(self, request: urllib.request.Request):
        return urllib.request.urlopen(request, timeout=self.timeout)

    def _api(self, url: str, payload: Optional[dict] = None, allow_404: bool = False):
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if data is not None:
            headers["Content-Type"] = "application/json"
        last = "no answer"
        for attempt in range(4):
            request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
            try:
                self.api_calls += 1
                with self._open(request) as response:
                    remaining = response.headers.get("x-ratelimit-remaining")
                    if remaining and remaining.isdigit():
                        self.remaining = int(remaining)
                    return json.load(response)
            except urllib.error.HTTPError as error:
                body = error.read().decode("utf-8", "replace")
                if error.code == 404 and allow_404:
                    return None
                if error.code == 404:
                    raise CheckError("repository not found (or it is private and no token was given)") from None
                if error.code == 401:
                    raise CheckError("GitHub rejected the token (401). Check GITHUB_TOKEN or GH_TOKEN.") from None
                limited = error.code in (403, 429) and (
                    "rate limit" in body.lower() or error.headers.get("x-ratelimit-remaining") == "0" or error.headers.get("retry-after")
                )
                if limited:
                    retry = error.headers.get("retry-after")
                    reset = error.headers.get("x-ratelimit-reset")
                    wait = int(retry) if retry and retry.isdigit() else 0
                    if not wait and reset and reset.isdigit():
                        wait = max(1, int(reset) - int(time.time()) + 1)
                    if wait and wait <= 60 and attempt < 3:
                        self.sleep(wait)
                        continue
                    hint = "" if self.token else " Set GITHUB_TOKEN (or log in with `gh auth login`) for a higher limit."
                    raise CheckError("GitHub API rate limit reached." + hint) from None
                if error.code in (500, 502, 503, 504):
                    last = f"HTTP {error.code}"
                    self.sleep(2 * (attempt + 1))
                    continue
                raise CheckError(f"GitHub API error HTTP {error.code}: {body[:160]}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as error:
                last = str(getattr(error, "reason", error)) or type(error).__name__
                self.sleep(2 * (attempt + 1))
        raise CheckError(f"could not reach GitHub: {last}")

    def rest(self, path: str, allow_404: bool = False):
        return self._api(path if path.startswith("http") else API + path, allow_404=allow_404)

    def graphql(self, query: str, variables: Optional[dict] = None) -> dict:
        if not self.token:
            raise CheckError("GraphQL needs a token")
        result = self._api(API + "/graphql", {"query": query, "variables": variables or {}})
        data = result.get("data") or {}
        rate = data.get("rateLimit") or {}
        if rate:
            self.remaining = rate.get("remaining")
            self.reset_at = rate.get("resetAt")
        errors = [e for e in result.get("errors") or [] if e.get("type") != "NOT_FOUND"]
        if errors and not data:
            raise CheckError("GitHub GraphQL error: " + str(errors[0].get("message"))[:200])
        return data

    def raw(self, owner: str, name: str, ref: str, path: str, private: bool = False) -> Optional[str]:
        """A file's text from raw.githubusercontent.com (no API rate limit), None when missing."""
        url = f"{RAW}/{owner}/{name}/{urllib.parse.quote(ref, safe='/')}/{urllib.parse.quote(path)}"
        headers = {"User-Agent": USER_AGENT}
        if (private or self.raw_auth) and self.token:
            headers["Authorization"] = f"token {self.token}"
        for attempt in range(4):
            try:
                self.raw_calls += 1
                with self._open(urllib.request.Request(url, headers=headers)) as response:
                    return response.read(MAX_FILE_BYTES).decode("utf-8", "replace")
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return None
                if error.code in (429, 500, 502, 503, 504) and attempt < 3:
                    retry = error.headers.get("retry-after")
                    self.sleep(int(retry) if retry and retry.isdigit() and int(retry) <= 60 else 3 * (attempt + 1))
                    continue
                raise CheckError(f"could not download {owner}/{name}/{path} (HTTP {error.code})") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
                self.sleep(1 + attempt)
        raise CheckError(f"could not download {owner}/{name}/{path}")


def fetch_page(url: str, timeout: int = 15, limit: int = 800_000) -> Optional[str]:
    """A public web page as text, or None. Used for guides linked from CONTRIBUTING."""
    if not url.startswith("https://"):
        return None
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain,*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            kind = response.headers.get("content-type", "")
            if not any(t in kind for t in ("text/", "html", "markdown", "xml")):
                return None
            raw = response.read(limit).decode(response.headers.get_content_charset() or "utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError, OSError, http.client.HTTPException):
        return None
    if "<html" in raw[:3000].lower() or "<body" in raw[:20000].lower():
        return html_to_text(raw, base_url=url)
    return raw


JUNK = re.compile(r"[{}\[\]\\<>=;|]")


def html_to_text(page: str, base_url: Optional[str] = None) -> str:
    """Turn an HTML page into plain text with markdown style headings and links."""
    page = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|aside|form|template|button)\b.*?</\1>", " ", page)
    page = re.sub(r"(?is)<!--.*?-->", " ", page)

    def anchor(m: "re.Match[str]") -> str:
        href = htmllib.unescape(m.group(1) or m.group(2) or "")
        label = re.sub(r"<[^>]+>", " ", m.group(3))
        label = re.sub(r"\s+", " ", htmllib.unescape(label)).strip()
        if not label or href.startswith(("#", "javascript:", "mailto:")):
            return " " + label + " "
        if base_url:
            href = urllib.parse.urljoin(base_url, href)
        return f" [{label}]({href}) " if href.startswith("https://") else " " + label + " "

    page = re.sub(r"(?is)<a\b[^>]*?href\s*=\s*(?:\"([^\"]*)\"|'([^']*)')[^>]*>(.*?)</a>", anchor, page)
    page = re.sub(r"(?is)<pre\b.*?</pre>", "\n", page)
    page = re.sub(
        r"(?is)<h([1-6])\b[^>]*>(.*?)</h\1>",
        lambda m: "\n\n" + "#" * int(m.group(1)) + " " + re.sub(r"<[^>]+>", " ", m.group(2)).replace("\n", " ") + "\n\n",
        page,
    )
    page = re.sub(r"(?i)<br\s*/?>", "\n", page)
    page = re.sub(r"(?i)</(?:p|div|tr|section|article|blockquote|ul|ol|dl|dd|dt|table)>", "\n\n", page)
    page = re.sub(r"(?i)<li\b[^>]*>", "\n- ", page)
    page = re.sub(r"(?i)</li>", "\n", page)
    page = re.sub(r"<[^>]+>", " ", page)
    page = htmllib.unescape(page)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in page.splitlines()]
    out: List[str] = []
    for line in lines:
        # leftovers of scripts and data in single page apps are not text
        bare = MD_LINK.sub(r"\1", line)
        if len(bare) > 2000 or (len(bare) > 40 and len(JUNK.findall(bare)) > len(bare) / 25):
            continue
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


@dataclass
class FileRef:
    path: str            # path inside the repo (shared files are "owner/.github/path")
    repo: str            # owner/name the file lives in
    file_path: str       # path inside that repo
    ref: str             # commit or branch for raw and blob links
    oid: Optional[str] = None
    size: Optional[int] = None
    private: bool = False

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}/blob/{self.ref}/{urllib.parse.quote(self.file_path)}"


@dataclass
class RepoFiles:
    repo: str
    description: str = ""
    stars: int = 0
    language: Optional[str] = None
    archived: bool = False
    fork_of: Optional[str] = None
    branch: str = "HEAD"
    commit: Optional[str] = None
    private: bool = False
    files: List[FileRef] = field(default_factory=list)
    homepage: str = ""


def pick_files(repo: str, ref: str, listing: Dict[str, List[dict]], private: bool = False) -> List[FileRef]:
    """Choose the policy files of a repo from directory listings.

    ``listing`` maps a folder ("" is the root) to entries with name, type,
    path and optional oid and size.
    """
    picked: List[FileRef] = []
    for folder in SCAN_DIRS:
        for entry in listing.get(folder) or []:
            if entry.get("type") in ("blob", "file") and (is_policy_file(entry["name"]) or (folder == "" and README.match(entry["name"]))):
                picked.append(FileRef(entry["path"], repo, entry["path"], ref, entry.get("oid"), entry.get("size"), private))
    for folder in TEMPLATE_DIRS:
        for entry in listing.get(folder) or []:
            if entry.get("type") in ("blob", "file") and re.search(r"\.(?:md|markdown|txt)$", entry["name"], re.I):
                picked.append(FileRef(entry["path"], repo, entry["path"], ref, entry.get("oid"), entry.get("size"), private))
    for folder in GUIDE_DIRS:
        for entry in listing.get(folder) or []:
            name = entry["name"]
            if entry.get("type") in ("blob", "file") and re.search(r"\.(?:md|markdown|rst|txt|adoc)$", name, re.I) and (
                GUIDE_FILE.search(name) or is_policy_file(name)
            ):
                picked.append(FileRef(entry["path"], repo, entry["path"], ref, entry.get("oid"), entry.get("size"), private))
    unique: Dict[str, FileRef] = {}
    for f in picked:
        if f.size is not None and f.size > MAX_FILE_BYTES:
            continue
        unique.setdefault(f.path.lower(), f)
    order = {"ai-policy": 0, "contributing": 1, "template": 2, "agents": 3, "guide": 4, "conduct": 5, "readme": 6}
    return sorted(unique.values(), key=lambda f: (order.get(file_kind(f.path), 9), f.path))[:18]


def pick_shared(owner: str, ref: str, listing: Dict[str, List[dict]], own: List[FileRef]) -> List[FileRef]:
    """Default files from the owner's ".github" repo for kinds the repo itself lacks."""
    have = {file_kind(f.path) for f in own}
    shared: List[FileRef] = []
    for f in pick_files(f"{owner}/.github", ref, listing):
        kind = file_kind(f.path)
        if kind in ("agents", "readme") or kind in have:
            continue  # agent files and READMEs only count for the repo that has them
        shared.append(FileRef(f"{owner}/.github/{f.file_path}", f.repo, f.file_path, ref, f.oid, f.size))
    return shared[:6]


TREE = "... on Tree { entries { name type path oid size } }"
DIR_ALIASES = {"": "d_root", ".github": "d_github", "docs": "d_docs"}
for _i, _d in enumerate(TEMPLATE_DIRS + GUIDE_DIRS):
    DIR_ALIASES[_d] = f"d_extra{_i}"


def tree_fields(folders: Iterable[str]) -> str:
    return " ".join(f"{DIR_ALIASES[d]}: object(expression: {json.dumps('HEAD:' + d)}) {{ {TREE} }}" for d in folders)


REPO_FIELDS = (
    "nameWithOwner description homepageUrl stargazerCount isArchived isPrivate isFork parent { nameWithOwner } "
    "primaryLanguage { name } defaultBranchRef { name target { oid } } "
)


def listing_from_graphql(node: dict, folders: Iterable[str]) -> Dict[str, List[dict]]:
    listing: Dict[str, List[dict]] = {}
    for folder in folders:
        tree = node.get(DIR_ALIASES[folder]) or {}
        listing[folder] = [e for e in tree.get("entries") or [] if e]
    return listing


def repo_files_from_graphql(node: dict, community: Optional[dict]) -> RepoFiles:
    repo = node["nameWithOwner"]
    owner = repo.split("/")[0]
    branch_ref = node.get("defaultBranchRef") or {}
    commit = ((branch_ref.get("target") or {}).get("oid")) or None
    ref = commit or branch_ref.get("name") or "HEAD"
    folders = list(DIR_ALIASES)
    own = pick_files(repo, ref, listing_from_graphql(node, folders), bool(node.get("isPrivate")))
    files = list(own)
    if community and repo.split("/")[1].lower() != ".github":
        cref = ((community.get("defaultBranchRef") or {}).get("target") or {}).get("oid") or "HEAD"
        files += pick_shared(owner, cref, listing_from_graphql(community, ("", ".github", "docs")), own)
    return RepoFiles(
        repo=repo,
        description=node.get("description") or "",
        stars=node.get("stargazerCount") or 0,
        language=(node.get("primaryLanguage") or {}).get("name"),
        archived=bool(node.get("isArchived")),
        fork_of=(node.get("parent") or {}).get("nameWithOwner"),
        branch=branch_ref.get("name") or "HEAD",
        commit=commit,
        private=bool(node.get("isPrivate")),
        files=files,
        homepage=node.get("homepageUrl") or "",
    )


def list_files_graphql(gh: GitHub, owner: str, name: str) -> RepoFiles:
    query = (
        "query($owner: String!, $name: String!) { rateLimit { cost remaining resetAt } "
        f"repository(owner: $owner, name: $name) {{ {REPO_FIELDS} {tree_fields(DIR_ALIASES)} }} "
        "community: repository(owner: $owner, name: \".github\") { defaultBranchRef { target { oid } } "
        f"{tree_fields(('', '.github', 'docs'))} }} }}"
    )
    data = gh.graphql(query, {"owner": owner, "name": name})
    node = data.get("repository")
    if not node:
        raise CheckError("repository not found (or the token cannot see it)")
    return repo_files_from_graphql(node, data.get("community"))


def _rest_listing(gh: GitHub, owner: str, name: str, ref: Optional[str], folders: Iterable[str]) -> Dict[str, List[dict]]:
    listing: Dict[str, List[dict]] = {}
    for folder in folders:
        path = f"/repos/{owner}/{name}/contents" + (f"/{urllib.parse.quote(folder)}" if folder else "")
        if ref:
            path += f"?ref={urllib.parse.quote(ref, safe='')}"
        items = gh.rest(path, allow_404=True)
        if isinstance(items, list):
            listing[folder] = [
                {"name": i["name"], "type": i["type"], "path": i["path"], "oid": i.get("sha"), "size": i.get("size")}
                for i in items
            ]
    return listing


def list_files_rest(gh: GitHub, owner: str, name: str) -> RepoFiles:
    """The same as list_files_graphql with a handful of REST calls, for use without a token."""
    meta = gh.rest(f"/repos/{owner}/{name}")
    repo = meta["full_name"]
    owner, name = repo.split("/")
    branch = meta.get("default_branch") or "HEAD"
    listing = _rest_listing(gh, owner, name, branch, [""])
    dirs = {e["name"].lower(): e["name"] for e in listing.get("") or [] if e["type"] == "dir"}
    extra = []
    if ".github" in dirs:
        extra.append(".github")
    if "docs" in dirs:
        extra.append("docs")
    for d in ("contributing", "contributing-docs"):
        if d in dirs:
            extra.append(dirs[d])
    listing.update(_rest_listing(gh, owner, name, branch, extra))
    sub = {e["name"].lower(): e["path"] for e in listing.get(".github") or [] if e["type"] == "dir"}
    later = [sub[k] for k in ("pull_request_template", "contributing") if k in sub]
    docsub = {e["name"].lower(): e["path"] for e in listing.get("docs") or [] if e["type"] == "dir"}
    if "contributing" in docsub:
        later.append(docsub["contributing"])
    listing.update(_rest_listing(gh, owner, name, branch, later))
    for folder in list(listing):
        for canonical in TEMPLATE_DIRS + GUIDE_DIRS:
            if folder.lower() == canonical.lower() and folder != canonical:
                listing[canonical] = listing.pop(folder)
    private = bool(meta.get("private"))
    own = pick_files(repo, branch, listing, private)
    files = list(own)
    if name.lower() != ".github" and {"contributing", "template", "ai-policy"} - {file_kind(f.path) for f in own}:
        clisting = _rest_listing(gh, owner, ".github", None, [""])
        if clisting.get(""):
            cdirs = {e["name"].lower() for e in clisting[""] if e["type"] == "dir"}
            if ".github" in cdirs:
                clisting.update(_rest_listing(gh, owner, ".github", None, [".github"]))
            files += pick_shared(owner, "HEAD", clisting, own)
    return RepoFiles(
        repo=repo,
        description=meta.get("description") or "",
        stars=meta.get("stargazers_count") or 0,
        language=meta.get("language"),
        archived=bool(meta.get("archived")),
        fork_of=(meta.get("parent") or {}).get("full_name"),
        branch=branch,
        commit=None,
        private=private,
        files=files,
        homepage=meta.get("homepage") or "",
    )


LINK = re.compile(r"\[([^\]]{0,200})\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)|`([^`<]{0,200})<([^>]+)>`_|(https?://[^\s)<>\]\"'`]+)")
# A link that leads to the AI rules: "AI policy", "/ai-usage", "llm-usage.html" ...
AI_LINK_URL = re.compile(
    r"(?:\b|_)(?:ai|llms?|genai|gen-ai|generative[-_]ai|artificial[-_]intelligence)[-_.]?"
    r"(?:(?:assisted|generated|tools?|coding)[-_.])?(?:polic|usage|use\b|contribut|guid|disclos|rules|covenant|statement)|"
    r"(?:polic\w*|usage|use|rules)[-_/](?:of[-_/]|on[-_/])?(?:ai|llms?|genai|generative)\b|"
    r"(?:contribut\w*|polic\w*|governance|devguide|dev-guide)/(?:[\w-]+/)*?[\w-]*?\b(?:ai|llms?|genai|generative-ai)"
    r"(?:\.html|\.md|\.rst|/|$)|slop",
    re.I,
)
AI_LINK_LABEL = re.compile(
    r"\b(?:AI|LLMs?|GenAI|generative AI|artificial intelligence|large language models?)\b.{0,40}?"
    r"\b(?:polic\w*|usage|use|contribut\w*|guidelines?|guidance|disclos\w*|rules?)\b|"
    r"\b(?:polic\w*|usage|use|guid\w*|rules?)\b.{0,20}?\b(?:AI|LLMs?|generative AI)\b",
    re.I,
)
GUIDE_LINK = re.compile(r"contribut|guideline|pull[-_]?request|submitting|patches|policy|policies", re.I)
# General sites never hold a project's own AI rules.
SKIP_HOSTS = re.compile(
    r"^(?:[\w-]+\.)*(?:github\.com|githubusercontent\.com|github\.blog|githubstatus\.com|docs\.github\.com|youtube\.com|"
    r"youtu\.be|wikipedia\.org|wikimedia\.org|twitter\.com|x\.com|discord\.(?:com|gg)|discordapp\.com|stackoverflow\.com|"
    r"stackexchange\.com|medium\.com|reddit\.com|linkedin\.com|facebook\.com|google\.com|goo\.gl|bit\.ly|"
    r"opensource\.guide|choosealicense\.com|contributor-covenant\.org|semver\.org|keepachangelog\.com|"
    r"conventionalcommits\.org|developercertificate\.org|creativecommons\.org|gnu\.org|spdx\.org|opensource\.org|"
    r"npmjs\.com|pypi\.org|crates\.io|rubygems\.org|nuget\.org|shields\.io|codecov\.io|cla-assistant\.io|"
    r"gitter\.im|slack\.com|matrix\.to|apache\.org/licenses|mozilla\.org/MPL|readthedocs\.org|python\.org/dev/peps)$",
    re.I,
)


def policy_links(text: str, base_repo: str, limit: int = 3, ai_only: bool = False) -> List[Tuple[str, bool]]:
    """Links in a contribution guide that probably lead to the AI rules.

    Returns (target, is_repo_path). A target is a URL, or a path inside the
    same repository. Links that name AI come first. With ``ai_only`` only
    those are returned.
    """
    return [(t, r) for t, r, _ in _policy_links(text, base_repo, limit, ai_only)]


def _policy_links(text: str, base_repo: str, limit: int = 3, ai_only: bool = False) -> List[Tuple[str, bool, bool]]:
    found: List[Tuple[int, str, bool]] = []
    seen = set()
    for m in LINK.finditer(text or ""):
        label = m.group(1) or m.group(3) or ""
        target = (m.group(2) or m.group(4) or m.group(5) or "").strip().rstrip(".,;:")
        if not target or target.startswith(("#", "mailto:")):
            continue
        low = target.lower()
        if re.search(r"\.(?:png|jpe?g|gif|svg|webp|ico|pdf|zip|gz|mp4|webm)(?:[?#]|$)", low):
            continue
        ai_link = bool(AI_LINK_URL.search(low) or AI_LINK_LABEL.search(label))
        if not ai_link and (ai_only or not GUIDE_LINK.search(low + " " + label.lower())):
            continue
        in_repo = False
        m_blob = re.match(r"https?://github\.com/([\w.-]+/[\w.-]+)/(?:blob|tree)/[^/]+/(.+?)(?:[?#].*)?$", target, re.I)
        if m_blob:
            if not re.search(r"\.(?:md|markdown|rst|txt|adoc)$", m_blob.group(2), re.I):
                continue
            if m_blob.group(1).lower() != base_repo.lower():
                target = f"{RAW}/{m_blob.group(1)}/HEAD/{m_blob.group(2)}"
            else:
                target, in_repo = m_blob.group(2), True
        elif not low.startswith(("http://", "https://")):
            target = target.split("#")[0].split("?")[0]
            if not target or not re.search(r"\.(?:md|markdown|rst|txt|adoc)$", target, re.I):
                continue
            in_repo = True
        elif low.startswith("http://"):
            continue
        else:
            host = urllib.parse.urlsplit(target).netloc.lower()
            if SKIP_HOSTS.match(host) or SKIP_HOSTS.match(host + urllib.parse.urlsplit(target).path[:20].lower()):
                continue
            target = target.split("#")[0]
        if target.lower() in seen:
            continue
        seen.add(target.lower())
        found.append((0 if ai_link else 1, target, in_repo))
    found.sort(key=lambda x: x[0])
    return [(t, r, order == 0) for order, t, r in found[:limit]]


GENERIC_TOKENS = {
    "lang", "team", "org", "dev", "docs", "doc", "project", "projects", "app", "apps", "labs", "lab", "the", "engine",
    "hq", "community", "foundation", "official", "core", "www", "com", "net", "src", "code", "open", "source", "inc",
    "github", "main", "tools", "tool", "framework", "library", "lib", "api", "sdk", "cli", "web", "site",
}
FORUM_HOST = re.compile(r"^(?:discuss|discourse|forum|forums|community|groups|blog|blogs|news|lists?|mail|mailman)\.", re.I)


def project_url(url: str, repo: str, homepage: str = "") -> bool:
    """True when a linked page belongs to the project itself.

    Policies often link to the policies of other projects ("inspired by the
    LLVM policy"), and to forum threads where a rule was discussed. Those are
    not the project's rule, so the checker only follows links to the
    project's own site, its homepage, or other repos of the same owner.
    """
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    owner = repo.split("/")[0].lower()
    if host == "raw.githubusercontent.com":
        return parts.path.lstrip("/").split("/")[0].lower() == owner
    if FORUM_HOST.match(host) or re.search(r"/t/[^/]+/\d+|/blog/|/news/|/discussions?/", parts.path):
        return False
    labels = host.split(".")
    if homepage:
        home = (urllib.parse.urlsplit(homepage).hostname or "").lower()
        if home and labels[-2:] == home.split(".")[-2:]:
            return True
    tokens = {t for t in re.split(r"[^a-z0-9]+", repo.lower()) if len(t) >= 3 and t not in GENERIC_TOKENS}
    names = [label for label in labels[:-1] if label not in ("www", "docs", "doc")]
    return any(t in label or (len(label) >= 4 and label in t) for t in tokens for label in names)


NOT_POLICY_PATH = re.compile(r"(?:^|/)(?:\.github/(?:workflows|actions|agents|prompts|instructions)|\.claude|\.cursor)/", re.I)


def _join_repo_path(base_file: str, target: str) -> str:
    """Resolve a relative link the way GitHub does: from the linking file's folder."""
    if target.startswith("/"):
        parts = target.split("/")
    else:
        folder = base_file.rsplit("/", 1)[0] if "/" in base_file else ""
        parts = (folder + "/" + target).split("/")
    out: List[str] = []
    for p in parts:
        if p in ("", "."):
            continue
        if p == "..":
            if out:
                out.pop()
            continue
        out.append(p)
    return "/".join(out)


@dataclass
class Result:
    repo: str
    policy: Optional[Policy] = None
    error: Optional[str] = None
    info: Optional[RepoFiles] = None
    checked_at: str = ""
    api_calls: int = 0
    raw_calls: int = 0

    @property
    def exit_code(self) -> int:
        return EXIT_ERROR if self.policy is None else self.policy.exit_code

    def to_dict(self) -> dict:
        data: Dict[str, object] = {"repo": self.repo, "checked_at": self.checked_at, "tool": f"ai-contribution-policy {__version__}"}
        if self.error:
            data.update({"verdict": "error", "error": self.error, "exit_code": EXIT_ERROR})
            return data
        assert self.policy is not None
        data.update(self.policy.to_dict())
        data["exit_code"] = self.exit_code
        if self.info:
            data["commit"] = self.info.commit
            data["branch"] = self.info.branch
            data["archived"] = self.info.archived
            if self.info.fork_of:
                data["fork_of"] = self.info.fork_of
        data["note"] = "Detection is automatic and can miss things. Open the evidence links to verify."
        return data


def read_texts(gh: GitHub, info: RepoFiles, follow_links: bool = True,
               blob_cache: Optional[Callable[[str], Optional[str]]] = None,
               blob_store: Optional[Callable[[str, str], None]] = None,
               page_fetcher: Callable[[str], Optional[str]] = fetch_page) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Download the picked files (raw), and up to three linked guides."""
    texts: Dict[str, str] = {}
    urls: Dict[str, str] = {}
    for f in info.files:
        text = blob_cache(f.oid) if (blob_cache and f.oid) else None
        if text is None:
            owner, name = f.repo.split("/")
            text = gh.raw(owner, name, f.ref, f.file_path, f.private)
            if text is not None and blob_store and f.oid:
                blob_store(f.oid, text)
        if text is None:
            continue
        texts[f.path] = text
        urls[f.path] = f.url
    if not follow_links:
        return texts, urls
    budget = 4
    owner, name = info.repo.split("/")
    shared_prefix = f"{owner}/.github/"
    queue: List[Tuple[int, str, str, bool]] = []  # (order, from path, target, in repo)

    def enqueue(path: str, text: str, ai_only: bool) -> None:
        raw_source = re.match(re.escape(RAW) + r"/([\w.-]+/[\w.-]+)/HEAD/(.+)$", path)
        base = raw_source.group(1) if raw_source else info.repo if not path.startswith(shared_prefix) else f"{owner}/.github"
        for target, in_repo, ai_link in _policy_links(text, base, limit=4, ai_only=ai_only):
            if raw_source and in_repo:
                # a relative link in a file of another repo of the same owner
                target, in_repo = f"{RAW}/{raw_source.group(1)}/HEAD/{_join_repo_path(raw_source.group(2), target)}", False
            if in_repo and NOT_POLICY_PATH.search(target):
                continue  # CI workflows and agent prompts are not rules for contributors
            queue.append((0 if ai_link else 1, path, target, in_repo))

    for path in sorted(texts, key=lambda p: (file_kind(p) != "contributing", p)):
        kind = file_kind(path)
        enqueue(path, texts[path], kind in ("agents", "readme", "conduct") or path.startswith(shared_prefix))
    done = {p.lower() for p in texts}
    while queue and budget > 0:
        queue.sort(key=lambda q: q[0])
        _, source, target, in_repo = queue.pop(0)
        if in_repo:
            if source.startswith(shared_prefix):
                repo_name, ref, base, prefix = ".github", "HEAD", source[len(shared_prefix):], shared_prefix
            elif source.startswith("http"):
                continue
            else:
                repo_name, ref, base, prefix = name, info.commit or info.branch, source, ""
            text = None
            for rel in dict.fromkeys([_join_repo_path(base, target), _join_repo_path("", target.lstrip("/"))]):
                if (prefix + rel).lower() in done:
                    text = None
                    break
                try:
                    text = gh.raw(owner, repo_name, ref, rel, info.private)
                except CheckError:
                    text = None  # a linked guide that fails to download is skipped
                if text is not None:
                    break
            if text is None:
                continue
            key = prefix + rel
            texts[key] = text
            urls[key] = f"https://github.com/{owner}/{repo_name}/blob/{ref}/{urllib.parse.quote(rel)}"
        else:
            if target.lower() in done or not project_url(target, info.repo, info.homepage):
                continue
            shared = re.match(re.escape(RAW) + r"/([\w.-]+)/\.github/HEAD/(.+)$", target)
            if shared and f"{shared.group(1)}/.github/{shared.group(2)}".lower() in done:
                continue  # the shared community file is already read
            page = page_fetcher(target)
            done.add(target.lower())
            if not page:
                continue
            key = target
            if target.startswith(RAW):
                m = re.match(re.escape(RAW) + r"/([\w.-]+/[\w.-]+)/HEAD/(.+)$", target)
                urls[key] = f"https://github.com/{m.group(1)}/blob/HEAD/{m.group(2)}" if m else target
            else:
                urls[key] = target
            texts[key] = page
        done.add(key.lower())
        budget -= 1
        if budget > 0:
            enqueue(key, texts[key], True)  # a second hop only for links that name AI
    return texts, urls


def check(repo_arg: str, token: Optional[str] = None, follow_links: bool = True, gh: Optional[GitHub] = None) -> Result:
    """Check one repository and return the verdict with evidence."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        owner, name = parse_repo(repo_arg)
    except CheckError as error:
        return Result(repo_arg, error=str(error), checked_at=now)
    gh = gh or GitHub(token)
    repo = f"{owner}/{name}"
    try:
        info = list_files_graphql(gh, owner, name) if gh.token else list_files_rest(gh, owner, name)
        repo = info.repo
        texts, urls = read_texts(gh, info, follow_links)
        policy = classify(texts, urls, curated_for(repo), repo)
        policy.files_checked = [f.path for f in info.files if f.path in texts] + [
            p for p in policy.files_checked if p not in {f.path for f in info.files}
        ]
    except CheckError as error:
        return Result(repo, error=str(error), checked_at=now, api_calls=gh.api_calls, raw_calls=gh.raw_calls)
    return Result(repo, policy, None, info, now, gh.api_calls, gh.raw_calls)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

COLORS = {"forbids": "31", "disclosure": "33", "allowed": "32", "agents": "36", "unclear": "35", "none": "37", "error": "31"}


def _paint(text: str, code: str, on: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if on else text


def format_text(result: Result, color: bool = False, max_evidence: int = 6) -> str:
    out: List[str] = []
    if result.error:
        out.append(_paint(f"{result.repo}: could not check", "1;31", color))
        out.append(f"  {result.error}")
        return "\n".join(out)
    policy = result.policy
    assert policy is not None
    head = f"{result.repo}: {policy.title}"
    out.append(_paint(head, "1;" + COLORS.get(policy.verdict, "37"), color))
    out.append(f"  {policy.meaning}")
    if policy.mixed:
        out.append("  The rules ban some AI use and allow the rest, so read the quoted lines.")
    if policy.agent_prs:
        out.append("  AI agents may not open pull requests here or post for you: a person has to do it.")
    if result.info and result.info.archived:
        out.append("  Note: this repository is archived.")
    shown = [e for e in policy.evidence if e.signal != "agents" or policy.verdict == "agents"][:max_evidence]
    if policy.agent_prs and policy.agent_prs not in shown:
        shown.append(policy.agent_prs)
    if shown or policy.closed:
        out.append("")
        out.append(_paint("Evidence", "1", color))
        for e in ([policy.closed] if policy.closed else []) + shown:
            where = e.file if (not e.line or e.file.startswith("http")) else f"{e.file}:{e.line}"
            tag = {"closed": "closed to outside PRs", "unclear": "also about AI"}.get(e.signal, e.signal)
            if e.agent_ban:
                tag = "no AI agent PRs"
            out.append(f"  [{tag}] {where}")
            if e.signal != "agents":
                out.append(f"    \"{e.text}\"")
            if e.url:
                out.append(f"    {_paint(e.url, '2', color)}")
    out.append("")
    out.append(_paint("What to do", "1", color))
    for step in advice(policy):
        out.append(f"  - {step}")
    out.append("")
    checked = ", ".join(policy.files_checked) if policy.files_checked else "no contribution files found"
    out.append(f"Checked: {checked}")
    out.append("Detection is automatic and can miss things. Open the links to verify.")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Claude Code hook: block `gh pr create` against repos that forbid AI
# ---------------------------------------------------------------------------

GH_PR_CREATE = re.compile(r"(?:^|[;&|(]\s*|\s)gh\s+pr\s+(?:create|new)\b")
REPO_FLAG = re.compile(r"(?:-R|--repo)(?:\s+|=)['\"]?([^\s'\"]+)")


def _git(args: List[str], cwd: Optional[str]) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=cwd or None, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def pr_target(command: str, cwd: Optional[str], resolve_fork: Optional[Callable[[str], Optional[str]]] = None) -> Optional[str]:
    """The repository a `gh pr create` command will open the pull request in."""
    m = REPO_FLAG.search(command)
    if m:
        try:
            return "/".join(parse_repo(m.group(1)))
        except CheckError:
            return None
    cd = re.match(r"^\s*cd\s+(['\"]?)([^'\"&;|]+)\1\s*(?:&&|;)", command)
    if cd:
        target = os.path.expanduser(cd.group(2).strip())
        cwd = target if os.path.isabs(target) else os.path.join(cwd or os.getcwd(), target)
    for remote in ("upstream", "origin"):
        url = _git(["remote", "get-url", remote], cwd)
        if not url:
            continue
        try:
            repo = "/".join(parse_repo(url))
        except CheckError:
            continue
        if remote == "origin" and resolve_fork:
            parent = resolve_fork(repo)
            if parent:
                return parent
        return repo
    return None


def _fork_parent(token: Optional[str]) -> Callable[[str], Optional[str]]:
    def resolve(repo: str) -> Optional[str]:
        try:
            meta = GitHub(token, timeout=10).rest(f"/repos/{repo}", allow_404=True) or {}
        except CheckError:
            return None
        return (meta.get("parent") or {}).get("full_name")
    return resolve


def hook_main(stdin_text: str, token: Optional[str] = None, checker: Callable[..., Result] = check) -> Tuple[int, str]:
    """Run as a Claude Code PreToolUse hook. Returns (exit code, stdout)."""
    if os.environ.get("AI_POLICY_HOOK") == "off":
        return 0, ""
    try:
        event = json.loads(stdin_text or "{}")
    except ValueError:
        return 0, ""
    if event.get("tool_name") != "Bash":
        return 0, ""
    command = str((event.get("tool_input") or {}).get("command") or "")
    if not GH_PR_CREATE.search(command):
        return 0, ""
    token = token if token is not None else find_token()
    repo = pr_target(command, event.get("cwd"), _fork_parent(token))
    if not repo:
        return 0, ""
    result = checker(repo, token=token)
    if result.policy is None:
        return 0, ""  # never block work because the check itself failed
    policy = result.policy
    lines = [e for e in policy.evidence if e.signal == policy.verdict][:3]
    quotes = " ".join(f"\"{e.text}\" ({e.url or e.file})" for e in lines)
    if policy.verdict == "forbids":
        reason = (
            f"{repo} forbids AI-assisted contributions, so this pull request must not be opened by an AI agent. "
            f"Evidence: {quotes} Tell the user, and do not try to work around this."
        )
        output = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": reason}}
        return 0, json.dumps(output)
    if policy.agent_prs:
        e = policy.agent_prs
        reason = (
            f"{repo} does not let AI agents open pull requests or post for the user: a person has to do it. "
            f"Evidence: \"{e.text}\" ({e.url or e.file}) Tell the user to open the pull request themselves, "
            f"and do not try to work around this."
        )
        output = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": reason}}
        return 0, json.dumps(output)
    if policy.verdict == "disclosure":
        context = (
            f"{repo} requires AI disclosure. Make sure the pull request body says which AI tool was used and how. "
            f"Evidence: {quotes}"
        )
        output = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context}}
        return 0, json.dumps(output)
    return 0, ""


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

EPILOG = """exit codes:
  0  nothing stops you (allowed with rules, agent instructions, unclear, or no policy)
  2  the project forbids AI-assisted contributions
  3  AI use must be disclosed
  1  the check failed (bad name, network, rate limit)

examples:
  ai-contribution-policy check ghostty-org/ghostty
  ai-contribution-policy check https://github.com/django/django --json
  ai-contribution-policy check owner/repo || echo "read the rules first"
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-contribution-policy",
        description="Check whether an open source project allows AI-assisted contributions, requires disclosure, or forbids them.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")
    chk = sub.add_parser("check", help="check one or more repositories", epilog=EPILOG,
                         formatter_class=argparse.RawDescriptionHelpFormatter)
    chk.add_argument("repos", nargs="+", metavar="REPO", help="owner/repo or a github.com URL")
    chk.add_argument("--json", action="store_true", help="print JSON instead of text")
    chk.add_argument("--token", help="GitHub token (default: GITHUB_TOKEN, GH_TOKEN or `gh auth token`)")
    chk.add_argument("--no-token", action="store_true", help="do not look for a token")
    chk.add_argument("--no-follow", action="store_true", help="do not read guides linked from CONTRIBUTING")
    chk.add_argument("--no-color", action="store_true", help="plain text output")
    chk.add_argument("--quiet", "-q", action="store_true", help="print only the verdict")
    sub.add_parser("hook", help="run as a Claude Code PreToolUse hook (reads the event on stdin)")
    sub.add_parser("verdicts", help="list the verdicts and exit codes")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] not in ("check", "hook", "verdicts", "-h", "--help", "--version"):
        args_list = ["check"] + args_list
    parser = build_parser()
    args = parser.parse_args(args_list)
    if args.command == "hook":
        code, out = hook_main(sys.stdin.read())
        if out:
            print(out)
        return code
    if args.command == "verdicts":
        for name in ORDER:
            title, meaning, code = VERDICTS[name]
            print(f"{name:<11} exit {code}  {title}: {meaning}")
        return 0
    if args.command != "check":
        parser.print_help()
        return EXIT_ERROR
    token = None if args.no_token else find_token(args.token)
    gh = GitHub(token)
    results = [check(r, token=token, follow_links=not args.no_follow, gh=gh) for r in args.repos]
    if args.json:
        payload = [r.to_dict() for r in results]
        print(json.dumps(payload[0] if len(payload) == 1 else payload, indent=2, ensure_ascii=False))
    else:
        color = not args.no_color and sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        for i, r in enumerate(results):
            if i:
                print("\n" + "-" * 60 + "\n")
            if args.quiet:
                print(f"{r.repo}: {r.policy.verdict if r.policy else 'error'}")
            else:
                print(format_text(r, color))
    codes = [r.exit_code for r in results]
    if 2 in codes:
        return 2
    if EXIT_ERROR in codes:
        return EXIT_ERROR
    if 3 in codes:
        return 3
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
