"""Billing: plans as data, webhook-driven entitlements, usage metering.

require_entitlement(feature) in entitlements.py is the ONLY way any route may
check a plan. Stripe writes org_billing through the webhook route; nothing
else does.
"""
