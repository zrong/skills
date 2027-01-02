"""只验证 TLS 和 SMTP 登录，绝不投递邮件。可随受信 worker 一起运行。"""

import smtplib
import ssl


def authenticate(host, port, username, password, *, implicit=False):
    if not all((host, username, password)) or not 0 < port <= 65535:
        raise ValueError("SMTP 配置不完整")
    context = ssl.create_default_context()
    client = smtplib.SMTP_SSL if implicit else smtplib.SMTP
    options = {"context": context} if implicit else {}
    with client(host, port, timeout=12, **options) as conn:
        if not implicit:
            conn.starttls(context=context)
        if conn.login(username, password)[0] != 235:
            raise ValueError("SMTP 认证未确认")
