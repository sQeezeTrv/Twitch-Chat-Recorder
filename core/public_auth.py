"""Public Twitch application authentication via Device Code Flow."""
from __future__ import annotations
import asyncio, logging, sqlite3, time, webbrowser
import aiohttp
from .paths import BASE_DIR, DB_PATH
LOGGER=logging.getLogger("ChatRecorder")
AUTH_CONTROL_DIR=BASE_DIR/"auth_control"
DEVICE_URL="https://id.twitch.tv/oauth2/device"
TOKEN_URL="https://id.twitch.tv/oauth2/token"
VALIDATE_URL="https://id.twitch.tv/oauth2/validate"

def send_public_auth_request(role: str) -> None:
    if role not in {"bot","owner"}: raise ValueError("Unknown authorization role.")
    AUTH_CONTROL_DIR.mkdir(parents=True,exist_ok=True)
    (AUTH_CONTROL_DIR/f"{time.time_ns()}_{role}.auth").write_text(role,encoding="utf-8")

async def validate_access_token(client_id: str, token: str) -> dict:
    timeout=aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(VALIDATE_URL,headers={"Authorization":f"OAuth {token}"}) as response:
            if response.status!=200: raise RuntimeError(f"Twitch token validation failed (HTTP {response.status}).")
            data=await response.json()
    if data.get("client_id")!=client_id or not data.get("user_id"):
        raise RuntimeError("Saved token belongs to another Twitch application or has no account ID.")
    return data

async def device_code_login(client_id: str, scopes: str, role_title: str) -> dict:
    if not client_id: raise ValueError("Client ID is empty.")
    timeout=aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(DEVICE_URL,data={"client_id":client_id,"scopes":" ".join(scopes.split())}) as response:
            payload=await response.json(content_type=None)
            if response.status!=200: raise RuntimeError(f"Could not start Twitch authorization (HTTP {response.status}).")
        device_code=str(payload.get("device_code") or "")
        user_code=str(payload.get("user_code") or "")
        verify_url=str(payload.get("verification_uri") or "")
        if not device_code or not user_code or not verify_url: raise RuntimeError("Twitch returned an incomplete Device Code response.")
        LOGGER.info("Авторизация %s: откройте %s и введите код %s",role_title,verify_url,user_code)
        try: webbrowser.open(verify_url)
        except Exception: pass
        interval=max(1,int(payload.get("interval") or 5))
        expires_at=time.monotonic()+max(30,int(payload.get("expires_in") or 600))
        while time.monotonic()<expires_at:
            await asyncio.sleep(interval)
            async with session.post(TOKEN_URL,data={"client_id":client_id,"device_code":device_code,
                "grant_type":"urn:ietf:params:oauth:grant-type:device_code"}) as response:
                result=await response.json(content_type=None)
                if response.status==200:
                    access=str(result.get("access_token") or "")
                    refresh=str(result.get("refresh_token") or "")
                    if not access or not refresh: raise RuntimeError("Twitch returned an incomplete token response.")
                    result.update(await validate_access_token(client_id,access))
                    return result
                error=str(result.get("message") or result.get("error") or "").lower()
                if error=="authorization_pending": continue
                if error=="slow_down": interval+=5; continue
                if error in {"expired_token","access_denied","unsupported_grant_type"}:
                    raise RuntimeError(f"Twitch Device Code authorization failed: {error}.")
                raise RuntimeError(f"Twitch Device Code authorization failed (HTTP {response.status}).")
    raise TimeoutError("Время ожидания авторизации Twitch истекло.")

async def get_saved_access_token(client_id: str, user_id: str) -> str:
    """Return a valid local user token, refreshing it with its stored refresh token if needed."""
    uid = str(user_id).strip()
    if not uid or not DB_PATH.exists():
        raise RuntimeError("Локальный токен Twitch не найден. Сначала авторизуй аккаунт.")
    try:
        with sqlite3.connect(DB_PATH, timeout=3) as connection:
            row = connection.execute(
                "SELECT token, refresh FROM tokens WHERE user_id = ?", (uid,)
            ).fetchone()
    except sqlite3.Error as exc:
        raise RuntimeError(f"Не удалось прочитать локальный токен: {exc}") from exc
    if not row or not row[0] or not row[1]:
        raise RuntimeError("Нет токена владельца. Авторизуй его в настройках.")
    access, refresh = str(row[0]), str(row[1])
    try:
        identity = await validate_access_token(client_id, access)
        if str(identity.get("user_id")) == uid:
            return access
    except Exception:
        pass
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(TOKEN_URL, data={
            "client_id": client_id, "grant_type": "refresh_token",
            "refresh_token": refresh,
        }) as response:
            payload = await response.json(content_type=None)
            if response.status != 200:
                reason = payload.get("message") or payload.get("error") or response.status
                raise RuntimeError(f"Не удалось обновить Twitch-токен: {reason}")
    new_access = str(payload.get("access_token") or "")
    new_refresh = str(payload.get("refresh_token") or refresh)
    if not new_access:
        raise RuntimeError("Twitch не вернул новый access token.")
    identity = await validate_access_token(client_id, new_access)
    if str(identity.get("user_id")) != uid:
        raise RuntimeError("Обновлённый токен принадлежит другому Twitch-аккаунту.")
    try:
        with sqlite3.connect(DB_PATH, timeout=3) as connection:
            connection.execute(
                "UPDATE tokens SET token = ?, refresh = ? WHERE user_id = ?",
                (new_access, new_refresh, uid),
            )
            connection.commit()
    except sqlite3.Error as exc:
        raise RuntimeError(f"Не удалось сохранить обновлённый Twitch-токен: {exc}") from exc
    return new_access

async def resolve_user_id(client_id: str, token: str, login: str) -> str | None:
    name=(login or "").strip().lstrip("@").lower()
    if not name: return None
    timeout=aiohttp.ClientTimeout(total=12)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get("https://api.twitch.tv/helix/users",params={"login":name},
            headers={"Client-Id":client_id,"Authorization":f"Bearer {token}"}) as response:
            if response.status!=200: raise RuntimeError(f"Twitch user lookup failed (HTTP {response.status}).")
            data=await response.json()
    users=data.get("data") or []
    return str(users[0].get("id")) if users else None
