"""kit-storage engine + agent, against temp trees with the local transport. Deletes only files it created."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kit_storage as ks  # noqa: E402

FINETUNE = {"step_re": r"^step_(\d+)$", "weights": ["model"], "resume": ["optimizer"]}
SKYRL = {"step_parent": "files", "step_re": r"^global_step_(\d+)$",
         "weights": ["policy/lora_adapter"],
         "resume": ["policy/model_world_size_*.pt", "policy/optim_world_size_*.pt", "trainer_state.pt"],
         "complete_marker": "trainer_state.pt"}


def w(p: Path, n: int = 4096) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)


def finetune_step(unit: Path, s: int, resume: bool = True) -> None:
    w(unit / f"step_{s:07d}" / "model" / "w.bin", 40960)
    if resume:
        w(unit / f"step_{s:07d}" / "optimizer" / "o.bin", 20480)


def skyrl_step(unit: Path, s: int, complete: bool = True) -> None:
    d = unit / "files" / f"global_step_{s}"
    w(d / "policy" / "lora_adapter" / "adapter_model.safetensors")
    w(d / "policy" / "model_world_size_2_rank_0.pt", 40960)
    if complete:
        w(d / "trainer_state.pt", 100)


@pytest.fixture
def proj(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    out = tmp_path / "outputs"
    cfg = {
        "project": "t", "state_dir": ".storage",
        "clusters": {"here": {"transport": "local", "python": sys.executable}},
        "layouts": {"finetune": FINETUNE, "skyrl": SKYRL},
        "units": [{"cluster": "here", "glob": str(out / "finetune" / "*"), "layout": "finetune", "group": "finetune"},
                  {"cluster": "here", "glob": str(out / "rl" / "*"), "layout": "skyrl", "group": "rl"}],
        "policy": {"grace_days": 0},
        "pins": {"ref_globs": ["docs/*.md"]},
    }
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    return repo, out


def ctx_of(repo):
    return ks.load_ctx(config=str(repo / "storage.yaml"))


def actions(plan, uid=None):
    return sorted((a["unit_id"], a["action"], a["step"]) for a in plan["actions"] if uid in (None, a["unit_id"]))


def test_scan_classifies_and_is_incremental(proj):
    repo, out = proj
    u = out / "finetune" / "run-a"
    for s in (500, 1000):
        finetune_step(u, s)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    rec = ks.load_index(ctx)["units"][f"here:{u}"]
    assert rec["id"] == "run-a" and set(rec["steps"]) == {"500", "1000"}
    st = rec["steps"]["500"]
    assert st["loadable"] and st["complete"] and st["resumable"] and not st["partial"]
    assert st["bytes"]["weights"] >= 40960 and st["bytes"]["resume"] >= 20480
    r = ks.scan(ctx, "here")
    assert r["records"][0].get("unchanged")


def test_policy_keeps_last_cited_best(proj):
    repo, out = proj
    u = out / "finetune" / "run-a"
    for s in (1, 2, 3, 4):
        finetune_step(u, s)
    (u / "ckpt_manifest.json").write_text(json.dumps({"training_complete": True, "best_eval_step": 3}))
    (repo / "docs").mkdir()
    (repo / "docs" / "r.md").write_text("we evaluate outputs/finetune/run-a/step_0000002 here\n")
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    plan = ks.make_plan(ctx)
    assert actions(plan) == [("run-a", "delete_step", 1), ("run-a", "drop_resume", 2), ("run-a", "drop_resume", 3),
                             ("run-a", "drop_resume", 4)]
    assert [a for a in plan["actions"] if a["step"] == 4][0]["drops_resume_point"]


def test_incomplete_run_keeps_resume_point(proj):
    repo, out = proj
    u = out / "finetune" / "crashed"
    for s in (1, 2):
        finetune_step(u, s)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    # step 1: not newest/cited/best -> deleted; step 2: newest loadable and the resume point -> untouched
    assert actions(ks.make_plan(ctx)) == [("crashed", "delete_step", 1)]
    assert actions(ks.make_plan(ctx, overrides={"keep_steps": "all"})) == [("crashed", "drop_resume", 1)]


def test_hard_pin_and_grace(proj):
    repo, out = proj
    for s in (1, 2):
        finetune_step(out / "finetune" / "keepme", s)
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["pins"]["keep"] = {"keepme": "paper fig 2"}
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert actions(ks.make_plan(ctx)) == [("keepme", "drop_resume", 1)]   # shards of old steps still go
    assert ks.make_plan(ctx, overrides={"grace_days": 7})["actions"] == []


def test_prune_dry_run_apply_and_stale_plan(proj, monkeypatch, capsys):
    repo, out = proj
    u = out / "finetune" / "b1"
    for s in (1, 2):
        finetune_step(u, s)
    (u / "ckpt_manifest.json").write_text(json.dumps({"training_complete": True}))
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    plan = ks.make_plan(ctx)
    p = ks.save_plan(ctx, plan)
    assert ks.prune(ctx, p, apply=False, verbose=True) == 0
    assert (u / "step_0000001").exists()
    monkeypatch.setattr(sys, "stdin", io.StringIO("delete\n"))
    assert ks.prune(ctx, p, apply=True, verbose=False) == 0
    assert not (u / "step_0000001").exists()
    assert (u / "step_0000002" / "model" / "w.bin").exists() and not (u / "step_0000002" / "optimizer").exists()
    assert len((ctx.state / "prune_log.csv").read_text().splitlines()) == 3
    monkeypatch.setattr(sys, "stdin", io.StringIO("delete\n"))
    assert ks.prune(ctx, p, apply=True, verbose=False) == 1   # same plan again: refused (fingerprint / gone)


def test_guards_fingerprint_and_resume_point(proj):
    repo, out = proj
    u = out / "finetune" / "g"
    for s in (1, 2):
        finetune_step(u, s)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    plan = ks.make_plan(ctx, overrides={"keep_steps": "all"})
    finetune_step(u, 3)   # a new checkpoint after the review
    res = ks.run_agent(ctx, "here", ks.agent_params(ctx, "here", "prune", actions=plan["actions"], apply=True))
    assert not res["results"][0]["ok"] and "fingerprint" in res["results"][0]["error"]
    # forged action: drop the resume point of an incomplete run
    ks.scan(ctx, "here")
    rec = ks.load_index(ctx)["units"][f"here:{u}"]
    forged = {"id": 0, "action": "drop_resume", "unit": str(u), "path": str(u), "step": 3,
              "fingerprint": rec["fingerprint"]}
    res = ks.run_agent(ctx, "here", ks.agent_params(ctx, "here", "prune", actions=[forged], apply=True))
    assert "resume point" in res["results"][0]["error"]
    # forged action on a dir outside every unit glob
    other = out / "elsewhere" / "x"
    finetune_step(other, 1)
    forged = dict(forged, unit=str(other), path=str(other), step=1)
    res = ks.run_agent(ctx, "here", ks.agent_params(ctx, "here", "prune", actions=[forged], apply=True))
    assert "unit glob" in res["results"][0]["error"]
    assert (other / "step_0000001" / "optimizer").exists()


def test_symlinked_resume_dir_is_refused(proj):
    repo, out = proj
    u = out / "finetune" / "s"
    finetune_step(u, 1, resume=False)
    finetune_step(u, 2)
    victim = out / "victim"
    w(victim / "keep.bin")
    os.symlink(victim, u / "step_0000001" / "optimizer")
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    rec = ks.load_index(ctx)["units"][f"here:{u}"]
    forged = {"id": 0, "action": "drop_resume", "unit": str(u), "path": str(u), "step": 1,
              "fingerprint": rec["fingerprint"]}
    ks.run_agent(ctx, "here", ks.agent_params(ctx, "here", "prune", actions=[forged], apply=True))
    assert (victim / "keep.bin").exists()


def test_skyrl_layout_partial_and_marker(proj):
    repo, out = proj
    u = out / "rl" / "run-1"
    skyrl_step(u, 10)
    skyrl_step(u, 20)
    skyrl_step(u, 30, complete=False)   # aborted save
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    st = ks.load_index(ctx)["units"][f"here:{u}"]["steps"]
    assert st["30"]["partial"] and not st["30"]["resumable"] and st["20"]["resumable"]
    plan = ks.make_plan(ctx, overrides={"keep_steps": "all"})
    assert actions(plan) == [("run-1", "drop_partial", 30), ("run-1", "drop_resume", 10)]
    p = ks.save_plan(ctx, plan)
    sys.stdin = io.StringIO("delete\n")
    try:
        assert ks.prune(ctx, p, apply=True, verbose=False) == 0
    finally:
        sys.stdin = sys.__stdin__
    assert (u / "files/global_step_10/policy/lora_adapter/adapter_model.safetensors").exists()
    assert not (u / "files/global_step_10/trainer_state.pt").exists()
    assert (u / "files/global_step_20/trainer_state.pt").exists()      # resume point
    assert not (u / "files/global_step_30/policy/model_world_size_2_rank_0.pt").exists()


def test_adapter_meta_and_pins(proj):
    repo, out = proj
    for s in (1, 2, 3):
        finetune_step(out / "finetune" / "a", s)
    (repo / "adapter.py").write_text(
        "def unit_meta(units, ctx):\n"
        "    return {k: {'complete': True, 'best_eval_step': 1, 'run_id': 'r1'} for k in units}\n"
        "def pins(units, ctx):\n"
        "    return {'soft': {'a': ['cited by doc X']}, 'ref_steps': {'a': [2]}}\n")
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["adapter"] = "adapter.py"
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    # keep 3 (newest), 2 (cited), 1 (best eval); all complete -> resume files of every step go
    assert actions(ks.make_plan(ctx)) == [("a", "drop_resume", 1), ("a", "drop_resume", 2), ("a", "drop_resume", 3)]


def test_release_override(proj):
    repo, out = proj
    for s in (1, 2, 3):
        finetune_step(out / "finetune" / "old", s)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    plan = ks.plan_release(ctx, "here", {"old"}, {"old": {2}})
    assert actions(plan) == [("old", "delete_step", 1), ("old", "delete_step", 3)]
    assert ks.plan_release(ctx, "here", {"nope"}, {})["refused"]["nope"].startswith("no present unit")


def test_ckpt_policy_manifest_owned_and_protected(proj):
    """ckpt_manifest.json (schema 1): owned steps are the trainer's to prune, protected
    steps are kept, owned resume state is stripped only once training is complete."""
    repo, out = proj
    u = out / "finetune" / "pol"
    for s in (1, 2, 3, 4):
        finetune_step(u, s)
    def man(complete, kts="last"):
        cks = [{"name": f"step_{s:07d}", "step": s, "path": str(u / f"step_{s:07d}"), "owned": s >= 3,
                "train_state": True, "protected": ["save_steps"] if s == 2 else [], "saved_by_run": "r"}
               for s in (1, 2, 3, 4)]
        (u / "ckpt_manifest.json").write_text(json.dumps(
            {"schema": 1, "run_id": "r", "policy": {"keep_last": 2, "keep_train_state": kts},
             "training_complete": complete, "checkpoints": cks}))
    man(False)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    # step 1: not owned, not protected/cited -> deleted. 2: protected; its resume files go (older than the resume
    # point). 3: owned, not the newest -> "last" strips it. 4: the newest owned step -> untouched.
    assert actions(ks.make_plan(ctx)) == [("pol", "delete_step", 1), ("pol", "drop_resume", 2),
                                          ("pol", "drop_resume", 3)]
    man(True)
    ks.scan(ctx, "here")
    # keep_train_state "last": owned step 3 is not the newest -> stripped (the trainer normally did it already);
    # the newest owned step 4 keeps its resume state even though training is complete (can be continued)
    assert actions(ks.make_plan(ctx)) == [("pol", "delete_step", 1), ("pol", "drop_resume", 2),
                                          ("pol", "drop_resume", 3)]
    man(True, kts="all")
    ks.scan(ctx, "here")
    assert actions(ks.make_plan(ctx)) == [("pol", "delete_step", 1), ("pol", "drop_resume", 2)]
    man(True, kts="none")
    ks.scan(ctx, "here")
    assert actions(ks.make_plan(ctx)) == [("pol", "delete_step", 1), ("pol", "drop_resume", 2),
                                          ("pol", "drop_resume", 3), ("pol", "drop_resume", 4)]
    man(False, kts="none")   # as "last" while training
    ks.scan(ctx, "here")
    assert actions(ks.make_plan(ctx)) == [("pol", "delete_step", 1), ("pol", "drop_resume", 2),
                                          ("pol", "drop_resume", 3)]


def test_symlinked_final_adapter_is_loadable(proj):
    """ckpt/step_N/adapter is a symlink to <out>/adapter for the final step."""
    repo, out = proj
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["layouts"]["lora"] = {"step_re": r"^step_(\d+)$", "weights": ["adapter"], "resume": ["train_state.pt"]}
    cfg["units"].append({"cluster": "here", "glob": str(out / "lora" / "*" / "ckpt"), "layout": "lora",
                         "id_re": r"/([^/]+)/ckpt$"})
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    o = out / "lora" / "lora-a"
    w(o / "adapter" / "adapter_model.safetensors")
    w(o / "ckpt" / "step_100" / "adapter" / "adapter_model.safetensors")
    w(o / "ckpt" / "step_100" / "train_state.pt")
    (o / "ckpt" / "step_200").mkdir(parents=True)
    os.symlink(o / "adapter", o / "ckpt" / "step_200" / "adapter")
    w(o / "ckpt" / "step_200" / "train_state.pt")
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    rec = ks.load_index(ctx)["units"][f"here:{o / 'ckpt'}"]
    assert rec["id"] == "lora-a" and rec["steps"]["200"]["loadable"]
    assert actions(ks.make_plan(ctx)) == [("lora-a", "delete_step", 100)]
    p = ks.save_plan(ctx, ks.make_plan(ctx))
    sys.stdin = io.StringIO("delete\n")
    try:
        assert ks.prune(ctx, p, apply=True, verbose=False) == 0
    finally:
        sys.stdin = sys.__stdin__
    assert (o / "adapter" / "adapter_model.safetensors").exists()


def test_best_eval_from_metrics_file(proj):
    repo, out = proj
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["layouts"]["finetune"]["best_eval"] = {"file": "metrics.jsonl", "metric": "val_loss", "mode": "min"}
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    u = out / "finetune" / "m"
    for s in (1, 2, 3):
        finetune_step(u, s)
    (u / "metrics.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"step": 0, "val_loss": 0.1}, {"step": 1, "val_loss": 0.5}, {"step": 2, "val_loss": 0.3},
        {"step": 2, "val_loss": 0.2}, {"step": 3, "val_loss": 0.4}]))
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert ks.load_index(ctx)["units"][f"here:{u}"]["manifest"]["best_eval_step"] == 2   # step 0 is not saved
    assert actions(ks.make_plan(ctx)) == [("m", "delete_step", 1), ("m", "drop_resume", 2)]


# ------------------------------------------------------------------ TTL: expiry report and promote


def ttl_proj(proj, tmp_path, **cluster_extra):
    """The proj fixture plus a TTL tree: a LoRA unit <out>/lora/<combo>/r1/ckpt whose round dir r1 is a
    symlink into <tmp>/ttl, and a finetune unit symlinked into TTL itself."""
    repo, out = proj
    ttl = tmp_path / "ttl"
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["clusters"]["here"].update(ttl_prefixes=[str(ttl) + "/"], ttl_days=60, **cluster_extra)
    cfg["layouts"]["lora"] = {"step_re": r"^step_(\d+)$", "weights": ["adapter"], "resume": ["train_state.pt"]}
    cfg["units"].append({"cluster": "here", "glob": str(out / "lora" / "*" / "*" / "ckpt"), "layout": "lora",
                         "id_re": r"/lora/([^/]+/[^/]+)/ckpt$", "promote_exclude": ["merged"]})
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    real = ttl / "lora" / "c" / "r1"
    w(real / "ckpt" / "step_10" / "adapter" / "adapter_model.safetensors")
    w(real / "ckpt" / "step_10" / "train_state.pt")
    w(real / "adapter" / "adapter_model.safetensors", 8192)
    w(real / "merged" / "model.safetensors", 100000)
    os.symlink(str(real / "adapter"), real / "ckpt" / "final")          # absolute link inside the tree
    (out / "lora" / "c").mkdir(parents=True)
    os.symlink(real, out / "lora" / "c" / "r1")
    lst = ttl / "finetune" / "lx"
    finetune_step(lst, 5)
    (out / "finetune").mkdir(parents=True, exist_ok=True)
    os.symlink(lst, out / "finetune" / "lx")
    return repo, out, ttl, real


def test_ttl_scan_reports_expiry_and_skips_plan(proj, tmp_path):
    repo, out, ttl, real = ttl_proj(proj, tmp_path)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    rec = ks.load_index(ctx)["units"][f"here:{out / 'lora' / 'c' / 'r1' / 'ckpt'}"]
    assert rec["storage"] == "ttl" and rec["ttl_link"] == str(out / "lora" / "c" / "r1")
    assert rec["ttl_oldest"] and rec["steps"]["10"]["ttl_oldest"]
    rows = {r["id"]: r for r in ks.ttl_report(ctx)}
    assert set(rows) == {"c/r1", "lx"} and 59 < rows["lx"]["days_left"] <= 60 and rows["lx"]["level"] == ""
    assert ks.make_plan(ctx)["untouched"]["ttl"]["units"] == 2
    # a cited unit whose kept step is about to expire is a WARN; later, its dangling symlink is an ERROR
    (repo / "docs").mkdir()
    (repo / "docs" / "a.md").write_text("we use lx/step_0000005\n")
    rows = {r["id"]: r for r in ks.ttl_report(ctx, now=rec["ttl_oldest"] + 50 * 86400)}
    assert rows["lx"]["level"] == "WARN" and rows["c/r1"]["level"] == ""
    import shutil
    shutil.rmtree(ttl / "finetune" / "lx")
    ks.scan(ctx, "here")
    rows = {r["id"]: r for r in ks.ttl_report(ctx)}
    assert rows["lx"]["status"] == "expired" and rows["lx"]["level"] == "ERROR"


def _promote_cfg(repo, ids):
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["pins"]["promote"] = {i: "paper" for i in ids}
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))


def test_promote_copies_and_swaps_the_symlink(proj, tmp_path, capsys):
    repo, out, ttl, real = ttl_proj(proj, tmp_path)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert ks.promote(ctx, "c/r1", "here", apply=False, min_idle_s=0) == 2    # not in pins.promote
    _promote_cfg(repo, ["c/r1"])
    ctx = ctx_of(repo)
    assert ks.promote(ctx, "c/r1", "here", apply=False, min_idle_s=3600) == 1  # just written: refused
    assert ks.promote(ctx, "c/r1", "here", apply=False, min_idle_s=0) == 0     # dry run changes nothing
    r1 = out / "lora" / "c" / "r1"
    assert r1.is_symlink()
    assert ks.promote(ctx, "c/r1", "here", apply=True, min_idle_s=0) == 0
    assert r1.is_dir() and not r1.is_symlink()
    a = r1 / "ckpt" / "step_10" / "adapter" / "adapter_model.safetensors"
    assert a.read_bytes() == (real / "ckpt" / "step_10" / "adapter" / "adapter_model.safetensors").read_bytes()
    assert os.stat(a).st_ino != os.stat(real / "ckpt" / "step_10" / "adapter" / "adapter_model.safetensors").st_ino
    assert os.readlink(r1 / "ckpt" / "final") == str(r1 / "adapter")           # re-aimed at the permanent name
    assert (r1 / "merged").is_symlink() and os.readlink(r1 / "merged") == str(real / "merged")   # excluded
    assert json.loads((r1 / ".promoted.json").read_text())["reason"] == "paper"
    assert (real / ".promoted_to").read_text().strip() == str(r1)
    assert not (out / "lora" / "c" / "r1.promote-tmp").exists() and not (out / "lora" / "c" / "r1.ttl-link").exists()
    u = ks.load_index(ctx)["units"][f"here:{r1 / 'ckpt'}"]
    assert u["storage"] == "permanent"
    assert "c/r1" in ks.compute_pins(ctx, ks.present_units(ks.load_index(ctx)), None).soft
    assert ks.promote(ctx, "c/r1", "here", apply=True, min_idle_s=0) == 0      # idempotent: already permanent
    assert "already in permanent storage" in capsys.readouterr().out
    assert len((ctx.state / "promote_log.csv").read_text().splitlines()) == 2   # header + one promote


def test_promote_quota_guard(proj, tmp_path):
    repo, out, ttl, real = ttl_proj(proj, tmp_path)
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["clusters"]["here"]["perm_quota"] = {"path": str(out), "gib": 1, "headroom_gib": 1}   # 0 GiB allowed
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    _promote_cfg(repo, ["lx"])
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert ks.promote(ctx, "lx", "here", apply=True, min_idle_s=0) == 1
    assert (out / "finetune" / "lx").is_symlink()
    assert ks.promote(ctx, "lx", "here", apply=True, min_idle_s=0, skip_quota=True) == 0
    assert not (out / "finetune" / "lx").is_symlink()


def test_promote_refuses_link_above_the_unit_glob(proj, tmp_path):
    """A symlink at or above the glob's static prefix (e.g. the whole outputs/ tree) is never promoted."""
    repo, out = proj
    ttl = tmp_path / "ttl"
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["clusters"]["here"]["ttl_prefixes"] = [str(ttl) + "/"]
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    finetune_step(ttl / "finetune" / "big", 1)
    os.symlink(ttl / "finetune", out / "finetune") if out.exists() else (out.mkdir(), os.symlink(ttl / "finetune", out / "finetune"))
    _promote_cfg(repo, ["big"])
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert ks.promote(ctx, "big", "here", apply=True, min_idle_s=0) == 1
    assert (out / "finetune").is_symlink()


# ------------------------------------------------------------------ demote


def demote_proj(proj, tmp_path):
    """proj plus TTL config (perm_root = the outputs tree, ttl_root under <tmp>/ttl), a demote glob for exports/*,
    one finetune unit and one export dir."""
    repo, out = proj
    ttl = tmp_path / "ttl"
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["clusters"]["here"].update(ttl_prefixes=[str(ttl) + "/"], ttl_days=60, perm_root=str(out),
                                   ttl_root=str(ttl / "proj"), demote_globs=[str(out / "exports" / "*")])
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    finetune_step(out / "finetune" / "la", 5)
    os.symlink(str(out / "finetune" / "la" / "step_0000005"), out / "finetune" / "la" / "latest")   # absolute, inside
    w(out / "exports" / "ex1" / "model.safetensors", 8192)
    w(out / "other" / "x" / "f.bin")
    return repo, out, ttl


def _demote_cfg(repo, d):
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["pins"]["demote"] = d
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))


def test_demote_moves_unit_and_export_then_promote_back(proj, tmp_path, capsys):
    repo, out, ttl = demote_proj(proj, tmp_path)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert ks.demote(ctx, "la", "here", apply=False, min_idle_s=0) == 2           # not in pins.demote
    _demote_cfg(repo, {"la": "old arm", "exports/ex1": "superseded", "other/x": "no glob"})
    ctx = ctx_of(repo)
    assert ks.demote(ctx, "la", "here", apply=False, min_idle_s=3600) == 1        # just written: refused
    assert ks.demote(ctx, "la", "here", apply=False, min_idle_s=0) == 0           # dry run changes nothing
    la = out / "finetune" / "la"
    assert la.is_dir() and not la.is_symlink()
    data = (la / "step_0000005" / "model" / "w.bin").read_bytes()
    assert ks.demote(ctx, "la", "here", apply=True, min_idle_s=0) == 0
    dest = ttl / "proj" / "finetune" / "la"
    assert la.is_symlink() and os.readlink(la) == str(dest)
    assert (la / "step_0000005" / "model" / "w.bin").read_bytes() == data
    assert (la / "latest" / "model" / "w.bin").exists()                          # absolute link still resolves
    assert json.loads((dest / ".demoted.json").read_text())["reason"] == "old arm"
    assert not (out / "finetune" / "la.demote-old").exists() and not (ttl / "proj" / "finetune" / "la.demote-tmp").exists()
    ks.scan(ctx, "here")
    assert ks.load_index(ctx)["units"][f"here:{la}"]["storage"] == "ttl"
    assert ks.demote(ctx, "la", "here", apply=True, min_idle_s=0) == 0           # idempotent
    assert "already in TTL" in capsys.readouterr().out
    # a non-unit dir by path relative to perm_root: allowed by demote_globs; one outside every glob is refused
    assert ks.demote(ctx, "exports/ex1", "here", apply=True, min_idle_s=0) == 0
    assert (out / "exports" / "ex1").is_symlink()
    assert ks.demote(ctx, "other/x", "here", apply=True, min_idle_s=0) == 1
    assert not (out / "other" / "x").is_symlink()
    assert len((ctx.state / "demote_log.csv").read_text().splitlines()) == 3      # header + two moves
    # promote brings both back (the export through demote_globs)
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["pins"]["demote"] = {}
    cfg["pins"]["promote"] = {"la": "back", "exports/ex1": "back"}
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    ctx = ctx_of(repo)
    assert ks.promote(ctx, "la", "here", apply=True, min_idle_s=0) == 0
    assert ks.promote(ctx, "exports/ex1", "here", apply=True, min_idle_s=0) == 0
    assert not la.is_symlink() and (la / "step_0000005" / "model" / "w.bin").read_bytes() == data
    assert not (out / "exports" / "ex1").is_symlink() and (out / "exports" / "ex1" / "model.safetensors").exists()


def test_demote_refuses_existing_destination_and_conflicting_pins(proj, tmp_path):
    repo, out, ttl = demote_proj(proj, tmp_path)
    w(ttl / "proj" / "exports" / "ex1" / "stale.bin")
    _demote_cfg(repo, {"exports/ex1": "x", "la": "y"})
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["pins"]["promote"] = {"la": "keep it"}
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert ks.demote(ctx, "exports/ex1", "here", apply=True, min_idle_s=0) == 1
    assert not (out / "exports" / "ex1").is_symlink()
    assert ks.demote(ctx, "la", "here", apply=True, min_idle_s=0) == 2
    assert not (out / "finetune" / "la").is_symlink()


# ------------------------------------------------------------------ archive / restore


def archive_proj(proj, tmp_path, monkeypatch, **extra):
    """proj plus archive config: source root = the outputs tree, archive root under <tmp>/archive, a glob for
    exports/*. Jobs live under a temp HOME."""
    repo, out = proj
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    arch = tmp_path / "archive"
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["clusters"]["here"].update(archive_root=str(arch / "proj"), archive_src_root=str(out),
                                   archive_globs=[str(out / "exports" / "*")], **extra)
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))
    finetune_step(out / "finetune" / "la", 100)
    (out / "finetune" / "la" / "link").symlink_to("step_0000100")
    w(out / "exports" / "ex1" / "model.safetensors", 8192)
    arch.mkdir()
    return repo, out, arch


def _archive_pins(repo, d):
    cfg = yaml.safe_load((repo / "storage.yaml").read_text())
    cfg["pins"]["archive"] = d
    (repo / "storage.yaml").write_text(yaml.safe_dump(cfg))


@pytest.mark.parametrize("compress", ["none", "zstd"])
def test_archive_then_restore_round_trip(proj, tmp_path, monkeypatch, capsys, compress):
    if compress == "zstd" and not __import__("shutil").which("zstd"):
        pytest.skip("no zstd")
    repo, out, arch = archive_proj(proj, tmp_path, monkeypatch, archive_compress=compress,
                                   archive_quota={"path": str(tmp_path / "archive"), "gib": 1, "headroom_gib": 0,
                                                  "max_files": 100, "files_headroom": 0})
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    assert ks.archive(ctx, ["la"], "here", apply=False, min_idle_s=0) == 2            # not in pins.archive
    _archive_pins(repo, {"la": "dead arm", "exports/ex1": "superseded", "other/x": "no glob"})
    ctx = ctx_of(repo)
    assert ks.archive(ctx, ["la"], "here", apply=True, min_idle_s=3600) == 1          # just written: refused
    assert ks.archive(ctx, ["la", "exports/ex1"], "here", apply=False, min_idle_s=0) == 0   # dry run
    assert (out / "finetune" / "la").is_dir() and not (arch / "proj").exists()
    (out / "other" / "x").mkdir(parents=True)
    assert ks.archive(ctx, ["other/x"], "here", apply=True, min_idle_s=0) == 1        # matches no glob
    assert ks.archive(ctx, ["la", "exports/ex1"], "here", apply=True, min_idle_s=0, wait_s=60) == 0
    ext = ".tar.zst" if compress == "zstd" else ".tar"
    tar = arch / "proj" / "finetune" / f"la{ext}"
    assert tar.is_file() and not (out / "finetune" / "la").exists()
    stub = json.loads((out / "finetune" / "la.ARCHIVED.json").read_text())
    assert stub["tar"] == str(tar) and stub["n_files"] == 2 and stub["n_links"] == 1 and stub["reason"] == "dead arm"
    import hashlib
    assert stub["sha256"] == hashlib.sha256(tar.read_bytes()).hexdigest()
    assert (arch / "proj" / f"exports/ex1{ext}").is_file() and not (out / "exports" / "ex1").exists()
    assert len((arch / "proj" / "kit-archive-index.jsonl").read_text().splitlines()) == 2
    log = ks.archive_log_rows(ctx)
    assert sorted(r["target"] for r in log) == ["exports/ex1", "la"] and all(r["action"] == "archive" for r in log)
    u = ks.load_index(ctx)["units"][f"here:{out / 'finetune' / 'la'}"]
    assert u["status"] == "archived" and u["archive"]["tar"] == str(tar)
    capsys.readouterr()
    ks.cmd_show(ctx, "la")
    assert "ARCHIVED" in capsys.readouterr().out
    ks.cmd_ls(ctx, None, 0, False, archived=True)
    o = capsys.readouterr().out
    assert "exports/ex1" in o and str(tar) in o
    assert ks.archive(ctx, ["la"], "here", apply=True, min_idle_s=0) == 0             # idempotent: archived already
    assert len(ks.archive_log_rows(ctx)) == 2
    # restore by unit id, and the non-unit dir by path (found through archive_log.csv once its stub is gone)
    (out / "exports" / "ex1.ARCHIVED.json").unlink()
    assert ks.restore(ctx, ["la", "exports/ex1"], "here", apply=True, wait_s=60) == 0
    assert (out / "finetune" / "la" / "step_0000100" / "model" / "w.bin").stat().st_size == 40960
    assert os.readlink(out / "finetune" / "la" / "link") == "step_0000100"
    assert (out / "exports" / "ex1" / "model.safetensors").is_file() and tar.is_file()
    assert not (out / "finetune" / "la.ARCHIVED.json").exists()
    assert ks.load_index(ctx)["units"][f"here:{out / 'finetune' / 'la'}"]["status"] == "present"
    assert [r["action"] for r in ks.archive_log_rows(ctx)].count("restore") == 2
    # archiving again: the old tar is in the way
    assert ks.archive(ctx, ["la"], "here", apply=True, min_idle_s=0) == 1


def test_archive_guards_quota_existing_tar_and_resume(proj, tmp_path, monkeypatch, capsys):
    repo, out, arch = archive_proj(proj, tmp_path, monkeypatch,
                                   archive_quota={"path": str(tmp_path / "archive"), "max_files": 3,
                                                  "files_headroom": 0})
    _archive_pins(repo, {"la": "x", "exports/ex1": "y", "exports/ex2": "z"})
    w(out / "exports" / "ex2" / "a", 10)
    ctx = ctx_of(repo)
    ks.scan(ctx, "here")
    (arch / "proj" / "exports").mkdir(parents=True)
    w(arch / "junk", 1)            # 3 entries already: proj, exports, junk
    assert ks.archive(ctx, ["la"], "here", apply=True, min_idle_s=0) == 1
    assert "file quota" in capsys.readouterr().out and (out / "finetune" / "la").is_dir()
    (arch / "junk").unlink()
    (arch / "proj" / "exports" / "ex1.tar").write_bytes(b"not ours")
    assert ks.archive(ctx, ["exports/ex1"], "here", apply=True, min_idle_s=0) == 1
    assert "already exists" in capsys.readouterr().out
    (arch / "proj" / "exports" / "ex1.tar").unlink()
    # a killed worker after the tar was written + hashed: the re-run re-verifies the tar and finishes
    path = str(out / "exports" / "ex2")
    import importlib.util
    spec = importlib.util.spec_from_file_location("kit_agent", ks.AGENT_SRC)
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    tar = str(arch / "proj" / "exports" / "ex2.tar")
    sha, _ = agent._write_tar(path, tar, "none")
    job = agent._job_dir(path, "archive")
    os.makedirs(job)
    agent._write_json(os.path.join(job, "state.json"), {"kind": "archive", "path": path, "tar": tar, "sha256": sha,
                                                          "status": "running", "pid": 999999999, "worker": "gone.py"})
    assert ks.archive(ctx, ["exports/ex2"], "here", apply=False, min_idle_s=0) == 0
    assert "resuming" in capsys.readouterr().out
    assert ks.archive(ctx, ["exports/ex2"], "here", apply=True, min_idle_s=0, wait_s=60) == 0
    assert not os.path.exists(path) and json.loads(open(path + ".ARCHIVED.json").read())["sha256"] == sha
