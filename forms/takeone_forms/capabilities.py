"""The forms' capabilities (registered in apps.ready): reading the answers and their files, marking
them as read or new, deleting them, and the module's settings.

Marking is a right of its own. Reading can't include it, because a read-only API key would then
change something; and somebody who answers people needs it without the right to delete."""

VIEW = "forms.answers.view"
MARK = "forms.answers.mark"
DELETE = "forms.answers.delete"
SETTINGS = "forms.settings.edit"
