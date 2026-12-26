"""The module registry's machinery: per website each module's switch, settings and
address prefixes (`service`, `prefixes`), stored in that website's schema
(`models.ModuleState`) and read once per request or job (`states`). The declarations
themselves are takeone_core.contracts.declaration."""
