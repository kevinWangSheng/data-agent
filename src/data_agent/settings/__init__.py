"""The settings: the per-scope store over the config files and the effective settings of a run
(.scratch/settings/spec.md "设置的两类键 (S7)", "存储与审计 (S9)"; ticket 158).

`store` keeps the settings keys of each scope (organisation, workspace, channel, person) in one
sqlite file, with the change history and the session index; `resolve` stacks the layers into the
effective config a run is given.
"""
