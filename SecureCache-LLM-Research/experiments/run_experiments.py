"""M3 runner: fresh private backend and authenticated policy gateway per matched run."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import csv
import datetime
import json
from importlib.metadata import version, PackageNotFoundError
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse
import uuid

import httpx

from experiments.performance_test import run
from monitoring.metrics_collector import fetch_metrics, verify_mode
from gateway.authentication import load_credentials, validate_secret
from gateway.policy_manager import backend_mode
from gateway.private_backend import backend_transport
from workloads.generator import ROOT, build_manifest, load_config, load_tokenizer, save_manifest


def plan(config, pilot=False):
    # Alternating order reduces consistent policy/order bias.
    counts = [config["tenant_counts"][0]] if pilot else config["tenant_counts"]
    overlaps = [max(config["shared_prefix_percentages"])] if pilot else config["shared_prefix_percentages"]
    reps = 1 if pilot else config["repetitions"]
    policies = tuple(config.get("policies", ("A", "B")))  # Historical M2 audit compatibility.
    if policies not in (("A", "B"), ("A", "B", "C")):
        raise ValueError("Policies must be [A, B] or [A, B, C]")
    for n in counts:
        for overlap in overlaps:
            for repeat in range(reps):
                shift = repeat % len(policies)
                yield n, overlap, repeat, config["seed"]+repeat, policies[shift:] + policies[:shift]


def ensure_port_free(url):
    parsed = urlparse(url)
    if parsed.hostname != "127.0.0.1" or parsed.port not in (8000, 8080):
        raise ValueError("Managed launch requires the original local origins")
    with socket.socket() as sock:
        sock.settimeout(1)
        if sock.connect_ex((parsed.hostname, parsed.port)) == 0:
            raise RuntimeError(f"Port {parsed.port} is occupied. Stop the existing service first.")


async def stop_process(proc):
    if proc.poll() is None:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.to_thread(proc.wait, 30)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            await asyncio.to_thread(proc.wait)


@asynccontextmanager
async def fresh_backend(config, condition, directory):
    """Launch a private backend and an immutable, authenticated gateway for one run."""
    ensure_port_free(config["backend_url"])  # Detect legacy TCP service, not used by M3.
    ensure_port_free(config["gateway_url"])
    mode = backend_mode(condition)
    directory.mkdir(parents=True, exist_ok=True)
    key = validate_secret(os.getenv("VLLM_API_KEY"), "Backend key")
    with tempfile.TemporaryDirectory(prefix="scllm-") as private_dir:
        old_socket = os.environ.get("SECURECACHE_SOCKET")
        os.environ["SECURECACHE_SOCKET"] = str(Path(private_dir) / "backend.sock")
        gateway_proc = None
        backend_proc = None
        with (directory / "backend.log").open("w", encoding="utf-8") as blog, \
                (directory / "gateway.log").open("w", encoding="utf-8") as glog:
            try:
                backend_env = dict(os.environ)
                for name in ("SECURECACHE_TENANT_KEYS", "SECURECACHE_TENANT_KEY",
                             "SECURECACHE_NAMESPACE_SECRET"):
                    backend_env.pop(name, None)
                backend_proc = subprocess.Popen(
                    ["bash", str(ROOT/"server/launch.sh"), mode], cwd=ROOT, env=backend_env,
                    stdout=blog, stderr=subprocess.STDOUT, start_new_session=True)
                deadline = time.monotonic() + config["startup_timeout_s"]
                async with httpx.AsyncClient(base_url=config["backend_url"], timeout=5,
                                             transport=backend_transport()) as client:
                    # Wait for real backend health and cache-config metrics.
                    while True:
                        if backend_proc.poll() is not None:
                            raise RuntimeError(f"Backend exited; see {directory/'backend.log'}")
                        try:
                            response = await client.get("/health")
                            response.raise_for_status()
                            _, snap = await fetch_metrics(config["backend_url"], config["model"],
                                                          allow_uninitialized=True)
                        except (httpx.HTTPError, ValueError):
                            if time.monotonic() >= deadline:
                                raise TimeoutError(f"Backend startup timed out; see {directory/'backend.log'}")
                            await asyncio.sleep(2)
                            continue
                        verify_mode(snap, condition, config["block_size"])
                        break
                    # The Unix socket is the network boundary; verify the additional API-key gate.
                    if (await client.get("/v1/models")).status_code != 401:
                        raise RuntimeError("Backend API key enforcement not observed")
                    result = await client.get("/v1/models", headers={"Authorization": f"Bearer {key}"})
                    result.raise_for_status()
                    ensure_port_free(config["backend_url"])
                gateway_env = dict(os.environ, SECURECACHE_POLICY=condition)
                gateway_env.pop("SECURECACHE_TENANT_KEY", None)
                gateway_proc = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "gateway.main:app", "--host", "127.0.0.1",
                     "--port", "8080"], cwd=ROOT, env=gateway_env,
                    stdout=glog, stderr=subprocess.STDOUT, start_new_session=True)
                deadline = time.monotonic() + config["startup_timeout_s"]
                async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
                    while True:
                        if gateway_proc.poll() is not None:
                            raise RuntimeError(f"Gateway exited; see {directory/'gateway.log'}")
                        try:
                            status = await client.get(config["gateway_url"]+"/health")
                            status.raise_for_status()
                        except httpx.HTTPError:
                            if time.monotonic() >= deadline:
                                raise TimeoutError("Gateway startup timed out")
                            await asyncio.sleep(.5)
                            continue
                        health = status.json()
                        if health.get("model") != config["model"] or health.get("policy") != condition:
                            raise RuntimeError("Gateway model/policy mismatch")
                        break
                yield
            finally:
                try:
                    if gateway_proc is not None:
                        await stop_process(gateway_proc)
                finally:
                    try:
                        if backend_proc is not None:
                            await stop_process(backend_proc)
                    finally:
                        if old_socket is None:
                            os.environ.pop("SECURECACHE_SOCKET", None)
                        else:
                            os.environ["SECURECACHE_SOCKET"] = old_socket


def git_metadata():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    return {"commit": git("rev-parse", "HEAD"), "working_tree_dirty": bool(git("status", "--porcelain"))}


def write_summary(path, summaries):
    if not summaries:
        return
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)


async def execute(config, pilot, output):
    # Pilot uses the same semantics, but fewer requests and a single matched pair.
    config = dict(config)
    if pilot:
        config["requests_per_run"] = max(config["tenant_counts"][0]*3, 6)
    ensure_port_free(config["backend_url"])
    ensure_port_free(config["gateway_url"])
    credentials = load_credentials()
    validate_secret(os.getenv("SECURECACHE_NAMESPACE_SECRET"), "Namespace secret")
    validate_secret(os.getenv("VLLM_API_KEY"), "Backend key")
    tokenizer = load_tokenizer(config)
    output.mkdir(parents=True, exist_ok=False)
    environment = {"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   "python": sys.version, "pilot": pilot, **git_metadata()}
    environment["versions"] = {}
    for package in ("vllm", "torch", "transformers", "fastapi", "httpx", "PyYAML"):
        try:
            environment["versions"][package] = version(package)
        except PackageNotFoundError:
            environment["versions"][package] = "not installed"
    try:
        environment["gpu"] = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            text=True).strip()
    except (OSError, subprocess.SubprocessError):
        environment["gpu"] = "unavailable"
    (output/"experiment_config.json").write_text(json.dumps(config, indent=2))
    (output/"environment.json").write_text(json.dumps(environment, indent=2))
    summaries = []
    for n, overlap, repeat, seed, conditions in plan(config, pilot):
        scenario = f"n{n}-o{overlap}-r{repeat}"
        manifest = build_manifest(config, tokenizer, n, overlap, seed)
        save_manifest(output/"manifests"/f"{scenario}.json", manifest)
        for condition in conditions:
            run_id = f"{scenario}-{condition}"
            directory = output/run_id
            print(f"Starting {run_id}", flush=True)
            async with fresh_backend(config, condition, directory):
                result = await run(config, manifest, condition, repeat, directory, run_id, credentials)
            summaries.append(result)
            write_summary(output/"summary.csv", summaries)
            print(f"{run_id}: {result['successful_requests']}/{result['attempted_requests']} OK; "
                  f"hits={result['cached_tokens']}; valid={result['valid']}", flush=True)
            if not result["valid"]:
                raise RuntimeError(f"Run failed validation: {result['validation_errors']}")
    print(f"All {len(summaries)} runs passed. Summary: {output/'summary.csv'}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=ROOT/"configs/experiment_config.yaml")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--plan", action="store_true", help="Print run matrix without starting GPU")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    config = load_config(args.config)
    if args.plan:
        for n, overlap, repeat, seed, conditions in plan(config, args.pilot):
            print(f"tenants={n} overlap={overlap} repeat={repeat} seed={seed}: {', '.join(conditions)}")
        return
    output = args.out or ROOT/"results/raw"/f"m3-{'pilot' if args.pilot else 'baseline'}-{uuid.uuid4().hex[:10]}"
    asyncio.run(execute(config, args.pilot, output))


if __name__ == "__main__":
    main()
