from eggie_api.domain.overlay import build_overlay, host_for
from eggie_api.domain.detect import WebSpec


def test_host_primary_is_bare_id_additional_prefixed_one_label_deep():
    # A site's wildcard certificate covers `*.<domain>` only; `api.myproj.d.io`
    # would fall outside it, so additional services share the label.
    assert host_for("myproj", WebSpec("app", 80), "d.io") == "myproj.d.io"
    assert host_for("myproj", WebSpec("api", 4000, subdomain="api"), "d.io") == "api--myproj.d.io"


def test_overlay_attaches_edge_network_and_router_labels():
    ov = build_overlay("myproj", [WebSpec("app", 8080)], "d.io")
    svc = ov["services"]["app"]
    assert svc["networks"] == ["default", "edge"]
    labels = svc["labels"]
    assert labels["traefik.enable"] == "true"
    assert labels["traefik.http.routers.myproj--app.rule"] == "Host(`myproj.d.io`)"
    assert labels["traefik.http.services.myproj--app.loadbalancer.server.port"] == "8080"
    assert ov["networks"]["edge"] == {"external": True}


def test_overlay_only_contains_web_services():
    ov = build_overlay("p", [WebSpec("web", 80)], "d.io")
    # redis/db never appear — the overlay is additive and touches only web svcs
    assert list(ov["services"].keys()) == ["web"]


def test_two_web_services_get_distinct_hosts_and_routers():
    ov = build_overlay("shop", [
        WebSpec("frontend", 3000),
        WebSpec("api", 4000, subdomain="api"),
    ], "d.io")
    fe = ov["services"]["frontend"]["labels"]
    api = ov["services"]["api"]["labels"]
    assert fe["traefik.http.routers.shop--frontend.rule"] == "Host(`shop.d.io`)"
    assert api["traefik.http.routers.shop--api.rule"] == "Host(`api--shop.d.io`)"


def test_a_second_domain_routes_every_web_service_on_both_hosts():
    ov = build_overlay("shop", [
        WebSpec("frontend", 3000),
        WebSpec("api", 4000, subdomain="api"),
    ], "d.io", also_on="localhost")
    fe = ov["services"]["frontend"]["labels"]
    api = ov["services"]["api"]["labels"]
    assert fe["traefik.http.routers.shop--frontend.rule"] == \
        "Host(`shop.d.io`) || Host(`shop.localhost`)"
    assert api["traefik.http.routers.shop--api.rule"] == \
        "Host(`api--shop.d.io`) || Host(`api--shop.localhost`)"


def test_every_service_gets_the_secret_names_and_web_routing_is_kept():
    ov = build_overlay("p", [WebSpec("web", 80)], "d.io",
                       services=["web", "worker"], secret_names={"B", "A"})
    assert ov["services"]["web"]["environment"] == ["A", "B"]
    assert "traefik.enable" in ov["services"]["web"]["labels"]
    assert ov["services"]["worker"] == {"environment": ["A", "B"]}


def test_non_web_services_get_the_secret_names_too():
    ov = build_overlay("p", [], "d.io", services=["db", "worker"],
                       secret_names=["KEY"])
    assert ov["services"] == {"db": {"environment": ["KEY"]},
                              "worker": {"environment": ["KEY"]}}


def test_no_secrets_leaves_the_overlay_as_before():
    ov = build_overlay("p", [WebSpec("web", 80)], "d.io", services=["web", "db"])
    assert "environment" not in ov["services"]["web"]
    assert "db" not in ov["services"]


def test_a_name_a_service_declares_is_not_listed_for_that_service():
    ov = build_overlay("p", [WebSpec("web", 80)], "d.io", services=["web", "worker"],
                       secret_names=["DATABASE_URL", "KEY"],
                       declared={"web": {"DATABASE_URL"}, "worker": set()})
    assert ov["services"]["web"]["environment"] == ["KEY"]
    assert ov["services"]["worker"]["environment"] == ["DATABASE_URL", "KEY"]


def test_a_service_that_declares_every_name_gets_no_environment_entry():
    ov = build_overlay("p", [], "d.io", services=["db"], secret_names=["A"],
                       declared={"db": {"A"}})
    assert "db" not in ov["services"]


def test_a_project_and_service_name_cannot_collide_across_projects():
    # Traefik drops a router defined twice: blog-api + web vs blog + api-web.
    a = build_overlay("blog-api", [WebSpec("web", 80)], "d.io")["services"]["web"]["labels"]
    b = build_overlay("blog", [WebSpec("api-web", 80)], "d.io")["services"]["api-web"]["labels"]
    assert not (set(a) & set(b)) - {"traefik.enable"}


def test_file_secret_mounts_in_every_service():
    path = "/opt/eggie/secrets/shop/ASC_API_KEY"
    ov = build_overlay("shop", [WebSpec("web", 80)], "d.io",
                       services=["web", "mobile"], secret_names=["ASC_API_KEY"],
                       file_secrets={"ASC_API_KEY": path})
    assert ov["secrets"] == {"ASC_API_KEY": {"file": path}}
    for service in ("web", "mobile"):
        assert ov["services"][service]["secrets"] == ["ASC_API_KEY"]
        assert ov["services"][service]["environment"] == ["ASC_API_KEY"]


def test_no_file_secrets_no_secrets_key():
    ov = build_overlay("p", [WebSpec("web", 80)], "d.io", services=["web", "db"],
                       secret_names=["TOKEN"])
    assert "secrets" not in ov
    assert all("secrets" not in s for s in ov["services"].values())


def test_declared_literal_keeps_its_own_env_but_still_mounts():
    ov = build_overlay("p", [], "d.io", services=["db"], secret_names=["KEY"],
                       declared={"db": {"KEY"}}, file_secrets={"KEY": "/x/KEY"})
    assert ov["services"]["db"] == {"secrets": ["KEY"]}
