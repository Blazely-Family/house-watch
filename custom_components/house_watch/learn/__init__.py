"""Learn stage: keep House Watch's picture of normal up to date.

Every observation that gets through Ingest is remembered (timeline, last
motion) and learned from (how often, how long, what value). Nothing here
decides whether something matters; that's Detect.
"""
