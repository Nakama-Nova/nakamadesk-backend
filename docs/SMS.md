# SMS codes through your own SMS company

The website texts a 6-digit code when a shopper verifies their mobile number. The owner
sets this up in the desktop app; nothing needs changing on the server.

## What you need

1. **DLT registration** with Jio, Airtel, BSNL or Vi (required by TRAI). It gives you:
   - Entity ID (Principal Entity ID)
   - Sender ID (the "header", for example `VRKSHA`)
   - Template ID, with the approved message text
2. **An SMS gateway account** (a company that actually sends the message). It gives you an
   API key and a "send SMS" web address. The DLT registration alone cannot send anything.

## The web address

Copy the address from the gateway's API document and put these placeholders where its
values go: `{phone}`, `{message}`, `{key}` (all three required), and `{sender}`,
`{entity_id}`, `{template_id}` if it asks for them. An example shape:

    https://sms.example.com/send?apikey={key}&to={phone}&text={message}&from={sender}&peid={entity_id}&tid={template_id}

`{phone}` is filled as `91XXXXXXXXXX`. The gateway must accept a GET request over https.

## The message

Type the approved template exactly, with `{code}` where the number goes. If it differs by
even one word, the operator drops the message.

## Checking

Use **Send test SMS**. It sends the message with code 123456 and shows the gateway's reply.
Many gateways reply "OK" even for a rejected message, so check that the phone received it.
