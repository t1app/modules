The module takes what visitors send with any form of the website: a question, a price request, a sign-up, an application with a CV. Each answer goes to the owner's email and is under Admin, Answers, with its files. There are no tools for it, and you never see the answers.

- **A form** is a ready one of `@takeone/kit/ready-forms`, or a `<Form>` of `@takeone/kit/forms` with fields of `@takeone/kit/inputs` and `@takeone/kit/choices`. This module gives it only its `onSend`: `onSend={useFormSender('contact.quote')}`, with the same prefix as its `k`. That is all: what the form asks is read from its texts, so there is nothing to register anywhere.
- **Every field's texts begin with the form's prefix** (`contact.quote.email.label`), and it has no `name` of its own. An answer without a label in the published texts is refused.
- The owner knows a form by its text `<prefix>.title`, when it has one, else by its page and its button.
- While the module is off, the forms show nothing: switch it on in the same reply. In the preview a form says its thanks, but nothing is kept or sent; tell the owner to try it on the published website.
- **The owner sets in Settings, Forms** (you can't): where the emails go, how many months the answers are kept (12), and a proof of work against machines, off; suggest that only to an owner who is flooded.
- **Never for a password or a card:** a form that asks for one is refused. Visitors sign in with the module `visitors`, and pay with the shop's checkout.
- Visitors get no email from a form. A form with files says so on the privacy page, if the website has one: what is sent, for what, and how long it is kept.
