"""What KIND of alert this is, declared by the place that raises it (2026-12-07, docs/WORK-REQUESTS.md).

Three buckets decide whether an alert enters the operator's fault pipeline (core/technical_escalation.fault):

    fault         something is broken - he gets it
    business      a business event (a buying signal, a lead, a team request, a quota half used, a review that held a
                  report as designed) - it is the owner's, in the alerts table as always, and NEVER enters his pipeline
    unclassified  the source declared nothing and the wording is not recognised - he gets it and decides first

THE SOURCE DECIDES, NOT THE WORDS. A call site that knows what it raises says so by wrapping its line:

    agent_alert(NAME, [business(f"client {cid}: asked for another landing page ...")])
    agent_alert(NAME, [broken(f"client {cid}: the mockup they asked for could NOT be composed ...")])

`business(...)` stays business whatever words it contains ("PayPal payment failure" of a client's card is a business
event). `broken(...)` is for a failure INSIDE a business flow - a purchase that did not record, a quote that could
not be built: it is a fault by source and still reaches him. An undeclared line is labelled by its wording, and an
unrecognised one is `unclassified`, never dropped.

No imports: every module may import this without a cycle.
"""


class Business(str):
    """A business event's alert line."""


class Broken(str):
    """A breakage's alert line, declared by its source."""


def business(line) -> Business:
    return Business(line)


def broken(line) -> Broken:
    return Broken(line)


def kind_of(line) -> str:
    return "business" if isinstance(line, Business) else "broken" if isinstance(line, Broken) else ""
