"""一次性 PostgreSQL 沙箱。资源只用本次 Docker 返回的 ID 清理。"""

import io
import json
import os
import re
import secrets
import subprocess
import tarfile
import time
from contextlib import ExitStack

from _audit import Audit, check
from _postgres import Database, docker, evidence, inspect, source

FILES = "/app/vikunja/files"


def docker_id(data):
    value = data.decode().strip()
    check(re.fullmatch("[a-f0-9]{64}", value))
    return value


def start(stack, net, image, env, *opts, volume=None):
    args = [item for key in env for item in ("-e", key)]
    cid = docker_id(
        docker(
            "run",
            "--pull=never",
            "-d",
            "--network",
            net,
            "--log-driver",
            "none",
            "--cpus",
            "1",
            "--pids-limit",
            "256",
            *opts,
            *args,
            image,
            env={**os.environ, **env},
        )
    )
    stack.callback(docker, "rm", "-fv", cid)
    meta = inspect(cid)
    (network,) = meta["NetworkSettings"]["Networks"].values()
    check(
        network["NetworkID"] == net
        and meta["Image"] == image
        and not meta["HostConfig"]["PortBindings"]
        and all(
            m["Type"] == "tmpfs"
            or (
                volume
                and m["Type"] == "volume"
                and m["Name"] == volume
                and m["Destination"] == FILES
            )
            for m in meta["Mounts"]
        )
    )
    return cid, network["IPAddress"]


def wait(cid, probe):
    for _ in range(60):
        check(inspect(cid)["State"]["Running"])
        try:
            if probe():
                return
        except (OSError, subprocess.CalledProcessError):
            pass
        time.sleep(1)
    raise TimeoutError


def sandbox(stack, image):
    net = docker_id(
        docker("network", "create", "--internal", "vk-lab-" + secrets.token_hex(10))
    )
    stack.callback(docker, "network", "rm", net)
    check(json.loads(docker("network", "inspect", net))[0]["Internal"])
    volumes = inspect(image, "image")["Config"].get("Volumes") or {}
    check(list(volumes) in (["/var/lib/postgresql"], ["/var/lib/postgresql/data"]))
    pg, ip = start(
        stack,
        net,
        image,
        {"POSTGRES_PASSWORD": secrets.token_hex(32)},
        "--memory",
        "1400m",
        "--tmpfs",
        next(iter(volumes)) + ":rw,size=900m",
        "--tmpfs",
        "/docker-entrypoint-initdb.d:rw,size=1m",
    )
    admin = Database(pg, "postgres", "postgres")
    wait(
        pg,
        lambda: docker("exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
        and admin.read("SELECT 1") == "1",
    )
    return net, admin, ip


def restore(admin, phase, backup):
    check(phase in ("upgrade", "rollback"))
    name, role, password = "db_" + phase, "role_" + phase, secrets.token_hex(24)
    admin.query(f"""SET log_statement='none'; SET log_min_error_statement='panic';
        CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '{password}';
        CREATE DATABASE {name} OWNER {role} TEMPLATE template0;
        REVOKE ALL ON DATABASE {name} FROM PUBLIC;""")
    docker(
        "exec",
        "-i",
        admin.container,
        "pg_restore",
        "-w",
        "--single-transaction",
        "--exit-on-error",
        "--no-owner",
        "--no-acl",
        "-U",
        role,
        "-d",
        name,
        data=backup,
    )
    db = Database(admin.container, role, name)
    check(
        db.read(
            "SELECT pg_get_userbyid(datdba)=current_user FROM pg_database WHERE datname=current_database()"
        )
        == "t"
    )
    return db, password


def copy_files(cid, files):
    if not files:
        return
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for index, content in files.items():
            entry = tarfile.TarInfo(str(index))
            entry.uid = entry.gid = 1000
            entry.mode = 0o600
            entry.size = len(content)
            tar.addfile(entry, io.BytesIO(content))
    docker("cp", "-a", "-", cid + ":" + FILES + "/", data=stream.getvalue())
    for index, content in files.items():
        data = docker("cp", cid + ":" + FILES + "/" + str(index), "-")
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            (entry,) = tar.getmembers()
            check(entry.isfile() and tar.extractfile(entry).read() == content)


def launch(stack, net, host, image, db, password):
    secret = secrets.token_hex(32)
    env = dict(
        VIKUNJA_SERVICE_PUBLICURL="http://localhost:3456/",
        VIKUNJA_SERVICE_SECRET=secret,
        VIKUNJA_SERVICE_JWTSECRET=secret,
        VIKUNJA_DATABASE_TYPE="postgres",
        VIKUNJA_DATABASE_HOST=host,
        VIKUNJA_DATABASE_USER=db.user,
        VIKUNJA_DATABASE_DATABASE=db.name,
        VIKUNJA_DATABASE_PASSWORD=password,
        VIKUNJA_MAILER_ENABLED="false",
        VIKUNJA_WEBHOOKS_ENABLED="false",
        VIKUNJA_SERVICE_ENABLEEMAILREMINDERS="false",
        VIKUNJA_SERVICE_ENABLEREGISTRATION="false",
    )
    volume = docker_id(
        docker(
            "volume",
            "create",
            "--driver",
            "local",
            "--opt",
            "type=tmpfs",
            "--opt",
            "device=tmpfs",
            "--opt",
            "o=size=180m,uid=1000,gid=1000,mode=0700",
        )
    )
    stack.callback(docker, "volume", "rm", volume)
    return start(
        stack,
        net,
        image,
        env,
        "--memory",
        "512m",
        "--user",
        "1000:1000",
        "--mount",
        "type=volume,src=" + volume + ",dst=" + FILES + ",volume-nocopy",
        volume=volume,
    )


def trial(net, admin, host, backup, original, files, links, args, phase):
    db, password = restore(admin, phase, backup)
    before = db.snapshot()[0]
    check(all(original["data"][k] == v for k, v in before["data"].items()))
    check(before["restricted"] and before["migrations"] == original["migrations"])
    upgrade = phase == "upgrade"
    image = args["target_id" if upgrade else "image_id"]
    expected = args["target" if upgrade else "source"]
    with ExitStack() as stack:
        cid, ip = launch(stack, net, host, image, db, password)
        api = Audit("http://" + ip + ":3456/api/v1", args["key"], internal=True)
        copy_files(cid, files)
        wait(cid, lambda: api.version() == expected)
        result = api.snapshot(args["week"], True, links)
        check(result["attachment_digest"] == original["data"]["attachment_digest"])
        after = db.snapshot()[0]
        check(after["restricted"] and after["data"] == before["data"])
        if upgrade:
            check(set(before["migrations"]) <= set(after["migrations"]))
        else:
            check(after == before)
        check(not inspect(cid)["RestartCount"] and inspect(cid)["State"]["Running"])
        return result, after["migrations"]


def rehearse(args, report):
    app, pg, db, root, env = source(args)
    report["stage"] = "images"
    target = inspect("vikunja/vikunja:" + args["target"], "image")
    check(
        target["Id"] == args["target_id"]
        and target["Config"]["Labels"]["org.opencontainers.image.version"].lstrip("v")
        == args["target"]
    )
    report["stage"] = "snapshot"
    original, files, links = evidence(db, root, keep=True)
    backup = db.dump()
    check(evidence(db, root)[0] == original)
    previous = None
    stack = ExitStack()
    try:
        report["stage"] = "isolation"
        net, admin, host = sandbox(stack, pg["Image"])
        check(
            admin.read("SHOW server_version_num") == db.read("SHOW server_version_num")
        )
        check(
            b"TABLE DATA public tasks"
            in docker(
                "exec", "-i", admin.container, "pg_restore", "--list", data=backup
            )
        )
        for phase in ("upgrade", "rollback"):
            report["stage"] = phase
            start_time = time.monotonic()
            result, ids = trial(
                net, admin, host, backup, original, files, links, args, phase
            )
            if previous is None:
                previous = result
                report.update(
                    api=result,
                    version=args["target"],
                    database=dict(
                        data=original["data"], migrations=ids, restricted=True
                    ),
                )
            else:
                check(previous == result)
            report[phase] = dict(
                seconds=round(time.monotonic() - start_time, 2), migrations=len(ids)
            )
    finally:
        stage = report["stage"]
        report["stage"] = "cleanup"
        stack.close()
        report["stage"] = stage
    report["stage"] = "consistency"
    current = inspect(app["Id"])["State"]
    check(current["Running"] and current["StartedAt"] == app["State"]["StartedAt"])
    report["cleanup"] = True
