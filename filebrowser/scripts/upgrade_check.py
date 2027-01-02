"""在 server-ops 的 uv 项目中只读检查 filebrowser 服务端。"""

if __name__ == "__main__":
    try:
        from server_core.compose_release import check_cli
    except ImportError:
        raise SystemExit("需要含 compose_release 的 server-ops。请检查运行环境。") from None

    raise SystemExit(
        check_cli(
            service="filebrowser",
            image="gtstef/filebrowser",
            repo="gtsteffaniak/filebrowser",
            suffix="-stable",
        )
    )
