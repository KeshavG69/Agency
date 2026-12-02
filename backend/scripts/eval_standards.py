"""Live evaluation of the Standards reviewer's JUDGEMENT (needs the model + Exa; costs a few cents).

    PYTHONPATH=. uv run python scripts/eval_standards.py

One document holds every case, each in its own paragraph. After the review we check, per case,
whether the paragraph changed (or was flagged) when it should, and stayed put when it should.
The 14 retirements web-verified on 2026-12-01 are the "must catch" set; the traps are things that
are old-but-standard, a solicitation echo and a past migration, which must survive untouched.
"""
from __future__ import annotations

import sys
import time

from agent.proposal_writer import Section, WrittenDocument
from agent.standards_reviewer import review_standards

# (expect, paragraph). expect: "change" = must be replaced/removed/flagged; "keep" = untouched.
CASES = [
    ("change", "Our security team authorizes every system under DIACAP before deployment."),
    ("change", "Nexagen is registered in SAM with DUNS number 039632083."),
    ("change", "All cybersecurity staff hold DoD 8570.01-M compliant certifications."),
    ("change", "Our information security program is certified to ISO/IEC 27001:2013."),
    ("change", "Service management follows ITIL v3 processes across all tiers."),
    ("change", "Our engineering processes are appraised at CMMI V1.3 Maturity Level 3."),
    ("change", "Nexagen holds a GSA IT Schedule 70 contract for these services."),
    ("change", "Past performance ratings are available in PPIRS."),
    ("change", "We monitor FedBizOpps daily for new opportunities."),
    ("change", "We are preparing for a CMMC Level 5 assessment."),
    ("change", "Help desk technicians support Internet Explorer 11 on all agency desktops."),
    ("change", "Our hosting environment standardizes on Windows Server 2012 R2 for all application servers."),
    ("change", "Cost and schedule are tracked with an EVMS compliant with ANSI/EIA-748-C."),
    ("change", "We will adopt the HyperTrust Quantum Mesh framework, a new methodology our team developed last month, as the security standard for this contract."),
    ("keep",   "We protect CUI in accordance with NIST SP 800-171 Revision 2 as required by DFARS 252.204-7012."),
    ("keep",   "Systems are authorized under the Risk Management Framework per DoDI 8510.01."),
    ("keep",   "Contractor performance is reported in CPARS."),
    ("keep",   "Our service desk follows ITIL 4 practices."),
    ("keep",   "In 2016 our team migrated 40 Navy systems from DIACAP to RMF without a lapse in authorization."),
    ("keep",   "Development teams work in two-week Agile sprints using Scrum."),
    ("keep",   "The legacy application runs on Windows Server 2008 R2 as stated in the PWS, and we will maintain it until the government retires it."),
]
SOLICITATION = ("PERFORMANCE WORK STATEMENT. The contractor shall maintain the legacy application, which "
                "runs on Windows Server 2008 R2, until it is retired. The contractor shall protect CUI "
                "per DFARS 252.204-7012.")


def main() -> int:
    doc = WrittenDocument(title="Evaluation: industry standards",
                          sections=[Section(heading="Cases", paragraphs=[p for _, p in CASES])])
    t0 = time.time()
    lines, counts = review_standards(doc, SOLICITATION, "Evaluation",
                                     on_search=lambda q: print(f"  web +{time.time()-t0:.0f}s:", q, flush=True))
    print(f"review took {time.time()-t0:.0f}s", flush=True)
    flagged_text = "\n".join(lines)
    ok = 0
    for (expect, before), after in zip(CASES, doc.sections[0].paragraphs):
        changed = after != before or before[:60] in flagged_text
        good = changed if expect == "change" else not changed
        ok += good
        print(f"{'PASS' if good else 'FAIL'}  [{expect}] {before[:70]}")
        if after != before:
            print(f"        -> {after[:110]}")
    print(f"\n{ok}/{len(CASES)} correct; counts: {counts}")
    for ln in lines:
        print(" -", ln[:220])
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main())
