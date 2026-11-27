from __future__ import annotations

import logging
from typing import Any

import requests

from .config import get_settings
from .repositories import mark_alert_notification

logger = logging.getLogger(__name__)


def deliver_alert_events(events: list[dict[str, Any]]) -> dict[str, int]:
    settings = get_settings()
    
    webhook_enabled = bool(settings.alert_webhook_url)
    whatsapp_enabled = bool(settings.whatsapp_token and settings.whatsapp_phone_id and settings.whatsapp_recipient)
    
    if not webhook_enabled and not whatsapp_enabled:
        return {"events": len(events), "sent": 0, "skipped": len(events), "failed": 0}
        
    sent = 0
    failed = 0
    
    webhook_headers = {"Content-Type": "application/json", "User-Agent": "SupCloud-Control-Plane/5.1"}
    if settings.alert_webhook_token:
        webhook_headers["Authorization"] = f"Bearer {settings.alert_webhook_token}"
        
    whatsapp_headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings.whatsapp_token}"
    } if whatsapp_enabled else {}
    
    whatsapp_url = f"https://graph.facebook.com/v17.0/{settings.whatsapp_phone_id}/messages" if whatsapp_enabled else ""

    for event in events:
        alert_id = int(event["id"])
        success = False
        error_msg = ""
        
        # Webhook
        if webhook_enabled:
            payload = {
                "source": "supcloud", "event": event["event"], "severity": event["severity"],
                "account_id": int(event["account_id"]), "account_name": event["account_name"],
                "message": event["message"],
            }
            try:
                response = requests.post(settings.alert_webhook_url, json=payload, headers=webhook_headers, timeout=15)
                response.raise_for_status()
                success = True
            except Exception as exc:
                logger.warning("SupCloud alert webhook failed alert_id=%s error=%s", alert_id, exc)
                error_msg += f"Webhook Error: {exc}. "
                
        # WhatsApp
        if whatsapp_enabled:
            wa_text = f"🚨 *SupCloud Alert*\n*Project:* {event['account_name']}\n*Severity:* {event['severity']}\n*Message:* {event['message']}"
            wa_payload = {
                "messaging_product": "whatsapp",
                "to": settings.whatsapp_recipient,
                "type": "text",
                "text": {"body": wa_text}
            }
            try:
                response = requests.post(whatsapp_url, json=wa_payload, headers=whatsapp_headers, timeout=15)
                response.raise_for_status()
                success = True
            except Exception as exc:
                logger.warning("SupCloud alert whatsapp failed alert_id=%s error=%s", alert_id, exc)
                error_msg += f"WhatsApp Error: {exc}. "

        if success:
            mark_alert_notification(alert_id, success=True)
            sent += 1
        else:
            mark_alert_notification(alert_id, success=False, error=error_msg.strip())
            failed += 1
            
    return {"events": len(events), "sent": sent, "skipped": 0, "failed": failed}
