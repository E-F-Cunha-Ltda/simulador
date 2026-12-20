"""The scripts of the outbound agents of the HML (SIM-AG-2).

Each script carries a python payload: the part that runs on the host of the HML. The tests
here extract that payload and exercise the pure logic of it -- the choice of the credential by
its prefix and the reading of the cost -- because both decisions were wrong on 2026-12-20 and
nothing in the repository proved it:

* the seed chose the active credential by the EXISTENCE of the file of the secret. A revoked
  secret stays on the disk, so the script said "nothing to do" and the agent of the EKS died in
  a crash loop (the ingest answered 401 and the unit restarted 88 times);
* the verification compared ``total_cost_usd`` with the expected value, but the overview of the
  API answers ``total_cost``: the comparison of the criterion 7 never happened.
"""

from __future__ import annotations

from pathlib import Path

VPS02 = Path(__file__).resolve().parents[3] / "deploy" / "vps02"
SEED = VPS02 / "scripts" / "seed-hml-agent.ps1"
VERIFY = VPS02 / "scripts" / "verify-agent.ps1"


def _payload(script: Path) -> str:
    """The python payload of a .ps1, without the line that runs it."""
    text = script.read_text(encoding="utf-8").replace("\r\n", "\n")
    start = text.index("$code = @'") + len("$code = @'")
    end = text.index("\n'@", start)
    body = text[start:end]
    marker = "raise SystemExit(main())"
    return body[: body.rindex(marker)]


def _namespace(script: Path) -> dict:
    """The payload of a script, imported (it is NOT run)."""
    namespace: dict = {"__name__": "hml_agent_payload"}
    exec(compile(_payload(script), str(script), "exec"), namespace)  # noqa: S102
    return namespace


def test_the_seed_chooses_the_credential_by_the_prefix_of_the_secret() -> None:
    # The prefix is what says whether the file of the host still carries the secret of an
    # ACTIVE credential: the API shows the secret only once.
    matching = _namespace(SEED)["matching_credential"]
    active = [
        {"id": "one", "prefix": "cpat_aaa", "active": True},
        {"id": "two", "prefix": "cpat_bbb", "active": True},
    ]
    assert matching(active, "cpat_bbbSECRET")["id"] == "two"
    assert matching(active, "cpat_aaaSECRET")["id"] == "one"


def test_the_seed_recognises_a_dead_secret_and_no_secret() -> None:
    matching = _namespace(SEED)["matching_credential"]
    active = [{"id": "one", "prefix": "cpat_aaa", "active": True}]
    # A revoked credential: the secret is on the disk but no active credential published it.
    assert matching(active, "cpat_zzzSECRET") is None
    # No secret at all on the host.
    assert matching(active, None) is None
    assert matching(active, "") is None


def test_the_seed_does_not_decide_by_the_existence_of_the_file() -> None:
    payload = _payload(SEED)
    assert "os.path.exists(secret_path)" not in payload
    assert "matching_credential(active, secret)" in payload
    # The duplicates are revoked: one active credential per cluster, the one of the host.
    assert "revoke_credential(cloud, quoted, row, token)" in payload


def test_the_verification_revokes_the_credential_that_the_agent_uses() -> None:
    matching = _namespace(VERIFY)["matching_credential"]
    active = [
        {"id": "one", "prefix": "cpat_aaa", "active": True},
        {"id": "two", "prefix": "cpat_bbb", "active": True},
    ]
    assert matching(active, "cpat_bbbSECRET")["id"] == "two"
    assert matching(active, "cpat_zzzSECRET") is None
    # The revocation never takes the first row of the listing: it takes the one of the host.
    assert "active[0]" not in _payload(VERIFY)


def test_the_verification_reads_the_cost_the_api_publishes() -> None:
    # The overview answers "total_cost"; the old name never existed in the answer.
    cost_of = _namespace(VERIFY)["cost_of"]
    assert cost_of({"data": {"total_cost": "316.7180"}}) == "316.7180"
    assert cost_of({"total_cost": "316.7180"}) == "316.7180"
    assert cost_of({"data": {"total_cost_usd": "12.5"}}) == "12.5"
    assert cost_of({"data": {}}) is None


def test_the_verification_compares_the_cost_inside_the_run() -> None:
    # "The billing is intact" is proved by the cost read before the check against the cost read
    # after it: a number given by the caller would compare another day.
    payload = _payload(VERIFY)
    assert "cost_before" in payload
    assert "str(total) == str(cost_before)" in payload

def test_the_sh_helper_keeps_the_output_of_a_failing_command() -> None:
    # "systemctl --user is-active" answers "failed" on the stdout and exits with 3 when
    # the unit is stopped: the state IS the evidence of the stop.
    sh = _namespace(VERIFY)["sh"]
    out, error = sh("exit 3", allow_failure=True)
    assert error is None
    out, error = sh("exit 3")
    assert out is None
    assert error is not None


def test_the_verification_proves_the_stop_with_a_known_state() -> None:
    # An unknown state (the reading failed) is not a proof of the stop.
    payload = _payload(VERIFY)
    assert "allow_failure" in payload
    assert "stopped_states" in payload
    assert "active in stopped_states" in payload

def test_the_verification_measures_the_runtime_before_and_after_the_items() -> None:
    # The HML is shared: a backend recreated in the middle of a measurement mixes two
    # environments. The fingerprint (container, image, start, revision) is what makes the
    # change visible, and the item "0 environment" is what says the run is valid.
    payload = _payload(VERIFY)
    assert "runtime_fingerprint" in payload
    assert "podman inspect" in payload
    assert "StartedAt" in payload
    assert "alembic current" in payload
    assert "0 environment" in payload
    assert payload.index("fingerprint_before = runtime_fingerprint()") < payload.index(
        "fingerprint_after = runtime_fingerprint()"
    )


def test_equal_fingerprints_mean_no_drift() -> None:
    drift = _namespace(VERIFY)["fingerprint_drift"]
    before = {
        "hml-backend": "a|b|c",
        "hml-worker": "d|e|f",
        "hml-beat": "g|h|i",
        "revision": "186_v186",
    }
    assert drift(before, dict(before)) == []


def test_every_field_of_the_fingerprint_is_watched() -> None:
    drift = _namespace(VERIFY)["fingerprint_drift"]
    before = {
        "hml-backend": "a|b|c",
        "hml-worker": "d|e|f",
        "hml-beat": "g|h|i",
        "revision": "186_v186",
    }
    for field, changed in (
        ("hml-backend", "x|y|z"),
        ("hml-worker", "x|y|z"),
        ("hml-beat", "x|y|z"),
        ("revision", "187_v187"),
    ):
        after = dict(before)
        after[field] = changed
        assert drift(before, after) == [field]


def test_a_changed_environment_is_a_failure_and_not_a_pass() -> None:
    namespace = _namespace(VERIFY)
    before = {"hml-backend": "a|b|c", "revision": "186_v186"}
    after = {"hml-backend": "x|y|z", "revision": "186_v186"}

    line = namespace["environment_line"](before, after)
    assert line.startswith("FAIL")
    assert "environment changed during the check" in line
    assert ("0 environment", "hml") in namespace["FAILURES"]

    namespace["FAILURES"].clear()
    line = namespace["environment_line"](before, dict(before))
    assert line.startswith("PASS")
    assert namespace["FAILURES"] == []


def test_the_payload_of_the_verification_still_compiles() -> None:
    compile(_payload(VERIFY), str(VERIFY), "exec")