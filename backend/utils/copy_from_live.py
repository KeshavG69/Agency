"""One-time copy of another Collecct deployment's data INTO this one (a move to a new host).

It only ever READS the source. It writes to the database this backend is configured for
(settings.MONGODB_URL, settings.GRAPH_DATABASE_*), never drops or replaces anything there, and
keeps every record's id, so running it again continues where it stopped.

Started by start.sh, in the background, when COPY_SOURCE_MONGODB_URL is set:

    COPY_SOURCE_MONGODB_URL   the source MongoDB address (required)
    COPY_SOURCE_MONGODB_DATABASE   its database name (default: this backend's)
    COPY_SOURCE_GRAPH_URL     the source FalkorDB as redis://[user]:password@host:port (optional)
    COPY_ONLY                 comma-separated collection names, to copy just those (testing)
    COPY_LIMIT                stop each collection after this many records (testing)

It refuses to run unless this deployment is safe to hold real accounts:
  - the destination is not the source, and is not a Railway database;
  - SECRET_KEY is set to something other than the built-in placeholder (the repo is public, so
    with the placeholder anyone could forge a login for the copied users);
  - SERVICE_ROLE is "web", so no worker or scheduler here reads the copied mailboxes or writes
    Outlook drafts / SharePoint files a second time while the source deployment still runs.

Remove COPY_SOURCE_* once the log says "copy finished".
"""
from __future__ import annotations

import os
import re
import sys
import time
from urllib.parse import unquote, urlparse

from pymongo import MongoClient
from pymongo.errors import BulkWriteError

from app.settings import settings

# Login leftovers, tied to the source's secret and address: useless here.
SKIP = {"refresh_tokens", "password_resets", "email_verifications", "invitations", "_copy_state"}
# The reference list of companies is nine tenths of the data: it goes last, after the real work.
LAST = ("companies",)
# Graphs left behind by test runs.
TEST_GRAPH = re.compile(r"__test|__trace__|testorg|_gmail_com$")
BATCH = 1000
PLACEHOLDER_SECRET = "your-secret-key-change-this-in-production"
STATE = "_copy_state"


def say(text: str) -> None:
    print(f"[copy] {text}", flush=True)


def host_of(url: str) -> str:
    """The server name in a database address, without the login."""
    rest = url.split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0]
    return rest.rsplit("@", 1)[-1].split(",", 1)[0].split(":", 1)[0].lower()


def is_railway(host: str) -> bool:
    return host.endswith(".rlwy.net") or host.endswith(".railway.internal") or host.endswith(".railway.app")


def refusal(source_url: str, destination_url: str, secret: str, role: str) -> str:
    """Why the copy must not run here, or "" when it may."""
    source, destination = host_of(source_url), host_of(destination_url)
    if not source:
        return "the source address is empty"
    if source == destination:
        return "the source and the destination are the same database"
    if is_railway(destination):
        return "the destination is a Railway database: this tool only fills a new host"
    if not secret or secret == PLACEHOLDER_SECRET:
        return "SECRET_KEY is not set here: set a fresh random value before real accounts arrive"
    if role != "web":
        return 'SERVICE_ROLE must be "web" here, so no scheduled job touches the copied accounts'
    return ""


def order(names: list[str], only: set[str]) -> list[str]:
    """Small collections first, the reference list last; the leftovers never."""
    keep = [n for n in sorted(names) if n not in SKIP and not n.startswith("system.") and (not only or n in only)]
    first = [n for n in ("organizations", "users") if n in keep]
    last = [n for n in LAST if n in keep]
    return first + [n for n in keep if n not in first and n not in last] + last


def copy_collection(source, destination, name: str, limit: int = 0) -> tuple[int, int]:
    """Copy one collection. Returns (records now here, records at the source)."""
    state = destination[STATE]
    seen = (state.find_one({"_id": name}) or {})
    total = source[name].estimated_document_count()
    if seen.get("done"):
        return destination[name].estimated_document_count(), total
    done = int(seen.get("read", 0))
    if done:
        say(f"{name}: continuing after {done:,} of {total:,}")
    cursor = source[name].find({}, sort=[("_id", 1)], skip=done, batch_size=BATCH)
    batch, failed, started = [], 0, time.time()

    def flush() -> None:
        nonlocal failed, done
        if not batch:
            return
        try:
            destination[name].insert_many(batch, ordered=False, bypass_document_validation=True)
        except BulkWriteError as error:
            # 11000 = this record is already here (an earlier run): that is the resume working.
            failed += sum(1 for e in error.details.get("writeErrors", []) if e.get("code") != 11000)
        done += len(batch)
        batch.clear()
        state.update_one({"_id": name}, {"$set": {"read": done}}, upsert=True)

    for record in cursor:
        batch.append(record)
        if len(batch) >= BATCH:
            flush()
            if done % 100_000 == 0:
                rate = done / max(time.time() - started, 1)
                say(f"{name}: {done:,} of {total:,} ({rate:,.0f} a second)")
        if limit and done + len(batch) >= limit:
            break
    flush()
    here = destination[name].estimated_document_count()
    if not limit:
        state.update_one({"_id": name}, {"$set": {"done": True, "failed": failed}}, upsert=True)
    if failed:
        say(f"{name}: {failed:,} records were refused by the destination")
    return here, total


def copy_mongo(source_url: str, source_db: str, only: set[str], limit: int) -> bool:
    source = MongoClient(source_url, serverSelectionTimeoutMS=20000)[source_db]
    destination = MongoClient(settings.MONGODB_URL, serverSelectionTimeoutMS=20000)[settings.MONGODB_DATABASE]
    names = order(source.list_collection_names(), only)
    say(f"copying {len(names)} collections from {host_of(source_url)} to {host_of(settings.MONGODB_URL)}")
    matched = True
    for name in names:
        try:
            here, there = copy_collection(source, destination, name, limit)
        except Exception as error:  # noqa: BLE001 — one bad collection must not stop the rest
            say(f"{name}: FAILED ({type(error).__name__}: {str(error)[:200]})")
            matched = False
            continue
        ok = here >= there or bool(limit)
        matched = matched and ok
        say(f"{name}: {here:,} here, {there:,} at the source{'' if ok else '  <-- DOES NOT MATCH'}")
    return matched


GRAPH_PAGE = 2000   # the source caps a result at 10,000 rows and a query at one second
GRAPH_WRITE = 500
MARK = "_copy_id"   # the source's node id, kept on each node only while its edges are drawn


def tick(name: str) -> str:
    return "`" + name.replace("`", "") + "`"


def graph_counts(graph) -> tuple[int, int]:
    nodes = graph.ro_query("MATCH (n) RETURN count(n)").result_set[0][0]
    edges = graph.ro_query("MATCH ()-[e]->() RETURN count(e)").result_set[0][0]
    return nodes, edges


def pages(graph, query: str):
    """Every row of a query whose first column is an id it is ordered by, a page at a time."""
    last = -1
    while True:
        rows = graph.ro_query(query, {"last": last, "page": GRAPH_PAGE}).result_set
        if not rows:
            return
        yield rows
        last = rows[-1][0]


def rebuild_graph(source, destination) -> None:
    """Draw the source graph again in the destination: nodes, then the edges between them."""
    labels_seen: set[str] = set()
    # An embedding is a vector, not a list: it reads back as a list, so the source says which
    # properties are vectors and they are written as vectors again (the search index needs that).
    vectors = "[k IN keys({x}) WHERE typeOf({x}[k]) = 'Vectorf32']"
    nodes = (
        "MATCH (n) WHERE id(n) > $last "
        f"RETURN id(n), labels(n), properties(n), {vectors.format(x='n')} ORDER BY id(n) LIMIT $page"
    )
    for rows in pages(source, nodes):
        groups: dict[tuple, list] = {}
        for node_id, labels, props, vector_keys in rows:
            key = (tuple(labels or ()), tuple(sorted(vector_keys or ())))
            groups.setdefault(key, []).append({"i": node_id, "p": props or {}})
        for (labels, vector_keys), items in groups.items():
            for label in labels:
                if label not in labels_seen:
                    labels_seen.add(label)
                    destination.query(f"CREATE INDEX FOR (n:{tick(label)}) ON (n.{MARK})")
            shape = "".join(":" + tick(label) for label in labels)
            as_vectors = "".join(f", n.{tick(k)} = vecf32(r.p.{tick(k)})" for k in vector_keys)
            for at in range(0, len(items), GRAPH_WRITE):
                destination.query(
                    f"UNWIND $rows AS r CREATE (n{shape}) SET n = r.p, n.{MARK} = r.i{as_vectors}",
                    {"rows": items[at:at + GRAPH_WRITE]},
                )
    edges = (
        "MATCH (a)-[e]->(b) WHERE id(e) > $last "
        f"RETURN id(e), type(e), properties(e), id(a), labels(a)[0], id(b), labels(b)[0], {vectors.format(x='e')} "
        "ORDER BY id(e) LIMIT $page"
    )
    for rows in pages(source, edges):
        groups = {}
        for _, kind, props, a, a_label, b, b_label, vector_keys in rows:
            key = (kind, a_label, b_label, tuple(sorted(vector_keys or ())))
            groups.setdefault(key, []).append({"a": a, "b": b, "p": props or {}})
        for (kind, a_label, b_label, vector_keys), items in groups.items():
            a_shape = ":" + tick(a_label) if a_label else ""
            b_shape = ":" + tick(b_label) if b_label else ""
            as_vectors = "".join(f", e.{tick(k)} = vecf32(r.p.{tick(k)})" for k in vector_keys)
            for at in range(0, len(items), GRAPH_WRITE):
                destination.query(
                    f"UNWIND $rows AS r MATCH (a{a_shape} {{{MARK}: r.a}}), (b{b_shape} {{{MARK}: r.b}}) "
                    f"CREATE (a)-[e:{tick(kind)}]->(b) SET e = r.p{as_vectors}",
                    {"rows": items[at:at + GRAPH_WRITE]},
                )
    for label in labels_seen:
        destination.query(f"DROP INDEX FOR (n:{tick(label)}) ON (n.{MARK})")
    destination.query(f"MATCH (n) WHERE n.{MARK} IS NOT NULL REMOVE n.{MARK}")


def copy_graphs(source_url: str) -> bool:
    """Copy each graph. A graph already complete here is left alone; one this tool left half
    drawn (its nodes still carry the marker) is drawn again from the start."""
    from falkordb import FalkorDB

    parts = urlparse(source_url)
    if (parts.hostname or "").lower() == settings.GRAPH_DATABASE_URL.lower():
        say("graphs: the source and the destination are the same server, skipped")
        return False
    source = FalkorDB(
        host=parts.hostname, port=parts.port or 6379, username=unquote(parts.username) if parts.username else None,
        password=unquote(parts.password) if parts.password else None,
    )
    destination = FalkorDB(
        host=settings.GRAPH_DATABASE_URL, port=int(settings.GRAPH_DATABASE_PORT),
        username=settings.GRAPH_DATABASE_USERNAME or None, password=settings.GRAPH_DATABASE_PASSWORD or None,
        ssl=settings.GRAPH_DATABASE_SSL,
    )
    names = sorted(n for n in source.list_graphs() if not TEST_GRAPH.search(n))
    here_already = set(destination.list_graphs())
    say(f"copying {len(names)} graphs")
    matched = True
    for name in names:
        try:
            there = graph_counts(source.select_graph(name))
            target = destination.select_graph(name)
            if name in here_already:
                if graph_counts(target) == there:
                    say(f"graph {name}: already here ({there[0]:,} nodes, {there[1]:,} edges)")
                    continue
                half = target.ro_query(f"MATCH (n) WHERE n.{MARK} IS NOT NULL RETURN count(n)").result_set[0][0]
                if not half:
                    say(f"graph {name}: a different graph of this name is already here, left alone")
                    matched = False
                    continue
                target.delete()
                target = destination.select_graph(name)
            if there == (0, 0):
                say(f"graph {name}: empty at the source, nothing to copy")
                continue
            rebuild_graph(source.select_graph(name), target)
            here = graph_counts(target)
            ok = here == there
            matched = matched and ok
            say(f"graph {name}: {here[0]:,} nodes and {here[1]:,} edges here, {there[0]:,} and {there[1]:,} at the source"
                f"{'' if ok else '  <-- DOES NOT MATCH'}")
        except Exception as error:  # noqa: BLE001
            say(f"graph {name}: FAILED ({type(error).__name__}: {str(error)[:200]})")
            matched = False
    return matched


def main() -> int:
    source_url = os.getenv("COPY_SOURCE_MONGODB_URL", "").strip()
    if not source_url:
        return 0
    why = refusal(source_url, settings.MONGODB_URL, os.getenv("SECRET_KEY", ""), os.getenv("SERVICE_ROLE", "all"))
    if why:
        say(f"NOT STARTED: {why}")
        return 1
    only = {n.strip() for n in os.getenv("COPY_ONLY", "").split(",") if n.strip()}
    limit = int(os.getenv("COPY_LIMIT", "0") or 0)
    source_db = os.getenv("COPY_SOURCE_MONGODB_DATABASE", "").strip() or settings.MONGODB_DATABASE
    graphs_ok = True
    graph_url = os.getenv("COPY_SOURCE_GRAPH_URL", "").strip()
    # Graphs first: they are small, and the reference list at the end of Mongo takes the longest.
    if graph_url and not only:
        try:
            graphs_ok = copy_graphs(graph_url)
        except Exception as error:  # noqa: BLE001
            say(f"graphs: FAILED ({type(error).__name__}: {str(error)[:200]})")
            graphs_ok = False
    mongo_ok = copy_mongo(source_url, source_db, only, limit)
    say("copy finished: everything matches" if mongo_ok and graphs_ok else "copy finished WITH DIFFERENCES: see the lines above")
    return 0 if mongo_ok and graphs_ok else 2


if __name__ == "__main__":
    sys.exit(main())
