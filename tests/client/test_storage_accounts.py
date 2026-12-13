import asyncio

from uuid import uuid4

import pytest

from Client.config import ClientConfig
from Client.storage import LocalStorage


def create_storage(
    tmp_path,
    server_url="https://server-a.example.com"
):

    return LocalStorage(
        ClientConfig(
            base_url=server_url,
            database_path=tmp_path / "client.db"
        )
    )


async def read_cursor(storage, account_id):

    async with storage.connection() as db:

        async with db.execute(
            """
            SELECT cursor
            FROM local_sync_state
            WHERE account_id = ?
            """,
            (account_id,)
        ) as cursor:

            return await cursor.fetchone()


def test_create_account(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        user_id = str(uuid4())

        account_id = await storage.get_or_create_account(
            user_id
        )

        assert account_id > 0

        assert await storage.get_account_id(
            user_id
        ) == account_id

        assert await read_cursor(
            storage, account_id
        ) == (None,)

    asyncio.run(run())


def test_account_creation_preserves_cursor(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        user_id = str(uuid4())

        account_id = await storage.get_or_create_account(
            user_id
        )

        async with storage.connection() as db:

            await db.execute(
                """
                UPDATE local_sync_state
                SET cursor = ?
                WHERE account_id = ?
                """,
                ("existing-cursor", account_id)
            )

        repeated = await storage.get_or_create_account(
            user_id
        )

        assert repeated == account_id

        assert await read_cursor(
            storage, account_id
        ) == ("existing-cursor",)

    asyncio.run(run())


def test_different_users(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        user_a = str(uuid4())
        user_b = str(uuid4())

        account_a = await storage.get_or_create_account(
            user_a
        )

        account_b = await storage.get_or_create_account(
            user_b
        )

        assert account_a != account_b

        assert await storage.get_account_id(
            user_a
        ) == account_a

        assert await storage.get_account_id(
            user_b
        ) == account_b

    asyncio.run(run())


def test_different_servers(tmp_path):

    async def run():

        first = create_storage(
            tmp_path,
            "https://server-a.example.com"
        )

        second = create_storage(
            tmp_path,
            "https://server-b.example.com"
        )

        await first.initialize()

        user_id = str(uuid4())

        account_a = await first.get_or_create_account(
            user_id
        )

        assert await second.get_account_id(
            user_id
        ) is None

        account_b = await second.get_or_create_account(
            user_id
        )

        assert account_a != account_b

        assert await first.get_account_id(
            user_id
        ) == account_a

        assert await second.get_account_id(
            user_id
        ) == account_b

    asyncio.run(run())


def test_unknown_account(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        user_id = str(uuid4())

        assert await storage.get_account_id(
            user_id
        ) is None

        assert await storage.delete_account(
            user_id
        ) is False

    asyncio.run(run())


def test_account_deletion_is_scoped(tmp_path):

    async def run():

        first = create_storage(tmp_path)

        second = create_storage(
            tmp_path,
            "https://server-b.example.com"
        )

        await first.initialize()

        user_a = str(uuid4())
        user_b = str(uuid4())

        account_a = await first.get_or_create_account(
            user_a
        )

        account_b = await first.get_or_create_account(
            user_b
        )

        account_c = await second.get_or_create_account(
            user_a
        )

        assert await first.delete_account(user_a)

        assert await first.get_account_id(
            user_a
        ) is None

        assert await read_cursor(
            first, account_a
        ) is None

        assert await first.get_account_id(
            user_b
        ) == account_b

        assert await second.get_account_id(
            user_a
        ) == account_c

        assert await read_cursor(
            first, account_b
        ) == (None,)

        assert await read_cursor(
            second, account_c
        ) == (None,)

        recreated = await first.get_or_create_account(
            user_a
        )

        assert recreated != account_a

        assert await read_cursor(
            first, recreated
        ) == (None,)

    asyncio.run(run())


def test_account_persists_after_reopen(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        user_id = str(uuid4())

        account_id = await storage.get_or_create_account(
            user_id
        )

        reopened = create_storage(tmp_path)

        await reopened.initialize()

        assert await reopened.get_account_id(
            user_id
        ) == account_id

        assert await reopened.get_or_create_account(
            user_id
        ) == account_id

    asyncio.run(run())


def test_concurrent_account_creation(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        user_id = str(uuid4())

        results = await asyncio.gather(
            *(
                create_storage(tmp_path)
                .get_or_create_account(user_id)

                for _ in range(10)
            )
        )

        assert len(set(results)) == 1

        account_id = results[0]

        async with storage.connection() as db:

            for table in (
                "local_accounts",
                "local_sync_state"
            ):

                async with db.execute(
                    f"SELECT COUNT(*) FROM {table}"
                ) as cursor:

                    assert await cursor.fetchone() == (1,)

        assert await read_cursor(
            storage, account_id
        ) == (None,)

    asyncio.run(run())


def test_uuid_normalization(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        user_id = str(uuid4())

        lower = await storage.get_or_create_account(
            user_id.lower()
        )

        upper = await storage.get_or_create_account(
            user_id.upper()
        )

        assert lower == upper

    asyncio.run(run())


@pytest.mark.parametrize(
    "invalid_user_id",
    [
        None,
        "",
        " ",
        "not-a-uuid",
        42
    ]
)
def test_invalid_user_id(
    tmp_path,
    invalid_user_id
):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        for method in (
            storage.get_account_id,
            storage.get_or_create_account,
            storage.delete_account
        ):

            with pytest.raises(
                ValueError,
                match="Invalid user ID"
            ):

                await method(invalid_user_id)

        async with storage.connection() as db:

            async with db.execute(
                "SELECT COUNT(*) FROM local_accounts"
            ) as cursor:

                assert await cursor.fetchone() == (0,)

    asyncio.run(run())
