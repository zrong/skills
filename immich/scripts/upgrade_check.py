"""在 server-ops 环境中核对 Immich 主服务和机器学习服务。"""

if __name__ == "__main__":
    try:
        from server_core.compose_release import check_cli
    except ImportError:
        raise SystemExit("需要支持关联容器检查的 server-ops。") from None

    raise SystemExit(
        check_cli(
            service="immich-server",
            image="ghcr.io/immich-app/immich-server",
            companion=(
                "immich-machine-learning",
                "ghcr.io/immich-app/immich-machine-learning",
            ),
            channels=("release", "latest"),
            repo="immich-app/immich",
        )
    )
