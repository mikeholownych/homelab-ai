# Release authority repository enforcement

The repository-owner entries in `.github/CODEOWNERS` identify paths requiring
owner review. The repository must enforce code-owner review through a protected
branch or ruleset, with bypass restricted to the authorized operator. The
repository owner is the proposed reviewer for these paths. The signing operator
must independently confirm that identity and the rule configuration. A
CODEOWNERS file alone does not enforce this restriction. Ordinary CI must use
read-only credentials for verification and must have no signing authority or
permission to bypass these rules. Until the external controls are verified,
exclusive control of the committed anchor is not established by repository
configuration alone.
