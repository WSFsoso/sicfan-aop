import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

from hub.config import Settings, get_settings


class EmailDeliveryError(Exception):
    pass


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    username: str
    password: str
    from_addr: str
    starttls: bool = True
    ssl_mode: bool = False
    timeout: float = 15.0


def env_smtp_config(settings: Settings | None = None) -> SmtpConfig | None:
    current = settings or get_settings()
    if not current.smtp_configured:
        return None
    password = (
        current.smtp_password.get_secret_value()
        if current.smtp_password is not None
        else ""
    )
    return SmtpConfig(
        host=current.smtp_host,
        port=current.smtp_port,
        username=current.smtp_username,
        password=password,
        from_addr=current.smtp_from,
        starttls=current.smtp_starttls,
        ssl_mode=current.smtp_ssl,
    )


def _open_client(config: SmtpConfig):
    if config.ssl_mode:
        return smtplib.SMTP_SSL(
            config.host,
            config.port,
            timeout=config.timeout,
            context=ssl.create_default_context(),
        )
    return smtplib.SMTP(config.host, config.port, timeout=config.timeout)


def _handshake(client, config: SmtpConfig) -> None:
    client.ehlo()
    if config.starttls and not config.ssl_mode:
        client.starttls(context=ssl.create_default_context())
        client.ehlo()
    if config.username:
        client.login(config.username, config.password)


def verify_smtp(config: SmtpConfig) -> None:
    """Connect, negotiate TLS and authenticate without sending a message."""
    if not config.host or not config.from_addr:
        raise EmailDeliveryError("SMTP 主机与发件人不能为空")
    try:
        with _open_client(config) as client:
            _handshake(client, config)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailDeliveryError("SMTP 认证失败，请检查邮箱账号与授权码") from exc
    except smtplib.SMTPNotSupportedError as exc:
        raise EmailDeliveryError("SMTP 服务器不支持所选加密方式（STARTTLS/SSL）") from exc
    except smtplib.SMTPConnectError as exc:
        raise EmailDeliveryError(
            f"无法连接 SMTP 服务器 {config.host}:{config.port}"
        ) from exc
    except smtplib.SMTPServerDisconnected as exc:
        raise EmailDeliveryError(
            "SMTP 服务器提前断开连接，请检查端口与加密方式"
        ) from exc
    except OSError as exc:
        raise EmailDeliveryError(
            f"无法连接 SMTP 服务器 {config.host}:{config.port}"
        ) from exc
    except smtplib.SMTPException as exc:
        raise EmailDeliveryError(f"SMTP 验证失败：{type(exc).__name__}") from exc


def send_email(
    recipient: str,
    subject: str,
    body: str,
    html_body: str | None = None,
    config: SmtpConfig | None = None,
) -> None:
    settings = get_settings()
    smtp = config if config is not None else env_smtp_config(settings)
    if smtp is None:
        raise EmailDeliveryError("SMTP is not configured")
    message = EmailMessage()
    message["From"] = smtp.from_addr
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    if html_body:
        message.add_alternative(html_body, subtype="html")
    try:
        with _open_client(smtp) as client:
            _handshake(client, smtp)
            client.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailDeliveryError("Email delivery failed") from exc
