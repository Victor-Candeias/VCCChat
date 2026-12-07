import warnings

from collections import Counter


def test_openapi_no_duplicate_operation_ids():

    from Server.main import app

    with warnings.catch_warnings():

        warnings.filterwarnings(
            "error",
            message="Duplicate Operation ID.*"
        )

        app.openapi_schema = None

        schema = app.openapi()

    methods = {
        "get", "post", "put", "patch",
        "delete", "head", "options", "trace"
    }

    operation_ids = [
        operation["operationId"]
        for path in schema["paths"].values()
        for method, operation in path.items()
        if method in methods
    ]

    counts = Counter(operation_ids)

    assert all(
        count == 1
        for count in counts.values()
    )


def test_no_duplicate_router_endpoints():

    from Server.api.auth import router as auth_router
    from Server.api.users import router as users_router
    from Server.api.conversations import (
        router as conversations_router
    )
    from Server.api.messages import router as messages_router

    routers = [
        auth_router,
        users_router,
        conversations_router,
        messages_router
    ]

    routes = Counter()

    for router in routers:

        for route in router.routes:

            for method in (
                getattr(route, "methods", []) or []
            ):

                routes[(method, route.path)] += 1

    duplicates = {
        key: count
        for key, count in routes.items()
        if count > 1
    }

    assert not duplicates, duplicates
