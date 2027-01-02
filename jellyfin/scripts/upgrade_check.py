"""在 server-ops 环境中核对 Jellyfin 官方镜像。"""

if __name__ == "__main__":
    try:
        from server_core.compose_release import check_cli
    except ImportError:
        raise SystemExit("需要支持两段版本号的 server-ops。") from None

    raise SystemExit(
        check_cli(
            service="jellyfin",
            image="jellyfin/jellyfin",
            channels=("latest",),
            short=True,
            repo="jellyfin/jellyfin",
        )
    )
