from typing import Any, Protocol

class FileVaultService(Protocol):
    async def search(
        self,
        keyword: str = "",
        *,
        session: str = "",
        day: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]: ...
    async def stats(self) -> dict[str, Any]: ...
