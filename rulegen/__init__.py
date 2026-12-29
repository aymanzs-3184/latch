"""Offline build tool: generates latch/rules/pack/*.yaml from the legislation itself.

Lives outside latch/ because it may call models and the network, and none of it ships in
the production image. See docs/plans/rule_authoring.md.
"""
