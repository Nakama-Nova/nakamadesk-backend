# Online payments (Razorpay)

Off until the owner switches it on. The free "pay by UPI" link keeps working either way.

## Setting up (owner)

1. In the Razorpay dashboard, make an API key (use **Test Mode** first) and add a
   webhook: URL `https://api.vrikshastudios.com/public/razorpay/webhook`, a secret you
   choose, events `payment.authorized` and `payment.captured`.
2. In the desktop app, open **Online payments**, enter the Key Id, Key Secret and
   Webhook Secret, and switch it on. Secrets are stored encrypted and never shown again.
3. Test and live mode have separate keys and separate webhooks.

## What happens

- The website offers "Pay online" only for an order staff have **confirmed** that still
  has money due. The customer may pay part (at least Rs 100) or all of it.
- A payment is written on the order only after Razorpay confirms it was captured, from
  the customer's browser or from the webhook, and only once.
- Razorpay settles to the bank after taking its fee. The books show the full amount
  into the bank; record Razorpay's fee as an expense from the settlement report.

## At the counter

With online payments on, New Bill has a **Razorpay** button: it shows a QR of a Razorpay
payment link for the whole bill, waits until Razorpay says it is paid, and makes the bill
with the payment number on it. The link dies after 30 minutes or when the window is
closed. Money taken with no bill made (a lost connection) is handed back the next time
the same person asks for the same amount that day.

## Refunds

Refund in the Razorpay dashboard, then void the payment on the order. A payment whose
note says "refund" arrived on a cancelled order or was more than was due.

## Keys

The encryption key comes from `SECRET_KEY`. If that changes, enter the keys again.
`API_PUBLIC_URL` changes the webhook address shown to the owner.
