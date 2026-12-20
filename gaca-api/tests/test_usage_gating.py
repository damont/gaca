"""A job's script only counts as a pre-run check if it can make Hermes skip the model. A script that
just fetches data for the model to read was hiding the biggest saving on the box."""
import json

from gaca_api.provisioning import usage_read
from gaca_api.schemas.usage import UsageLine
from gaca_api.services import usage as usage_service


def profile(tmp_path, jobs, scripts):
    (tmp_path / "cron").mkdir()
    (tmp_path / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    (tmp_path / "scripts").mkdir()
    for name, text in scripts.items():
        (tmp_path / "scripts" / name).write_text(text)
    return tmp_path


def test_the_reader_says_whether_each_script_can_skip_the_model(tmp_path):
    home = profile(tmp_path, [
        {"id": "a", "name": "fetch-only", "script": "fetch.py"},
        {"id": "b", "name": "gated", "script": "gate.py"},
        {"id": "c", "name": "missing", "script": "gone.py"},
        {"id": "d", "name": "sneaky", "script": "../x.py"},
        {"id": "e", "name": "plain"},
    ], {"fetch.py": "print('{}')", "gate.py": "print('{\"wakeAgent\": false}')"})
    gates = {job["name"]: job["script_gates"] for job in usage_read._jobs(home)}
    assert gates == {"fetch-only": False, "gated": True, "missing": None, "sneaky": None, "plain": None}


def test_a_script_that_cannot_skip_the_model_does_not_count_as_a_pre_run():
    job = {"id": "j1", "name": "prices", "script": "fetch.py", "script_gates": False}
    group = {"kind": "job", "job_id": "j1", "runs": 100, "silent_runs": 90, "calls": 900,
             "prompt_tokens": 50_000_000, "output_tokens": 100_000, "cache_read_tokens": 1}
    line = usage_service._line("trading", group, {"j1": job})
    assert line.has_prerun is False and line.has_ungated_script is True


def test_such_a_job_gets_the_pre_run_finding_and_its_wording_says_why():
    line = UsageLine(crew="trading", kind="automation", automation_id="j1", name="prices", runs=100, silent_runs=90,
                     calls=900, prompt_tokens=50_000_000, cached_tokens=1, output_tokens=1000, total_tokens=50_001_000,
                     share=0.6, has_prerun=False, has_ungated_script=True)
    [finding] = usage_service.findings([line], 7)
    assert finding.rule == "prerun" and "only fetches data" in finding.detail
