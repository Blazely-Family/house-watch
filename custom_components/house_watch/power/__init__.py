"""Power stage: meters picked in Configure become plain facts.

Raw watts and volts mean little to a language model, and "unusual for this
hour" is the wrong test for anything that runs in bursts. So the meters the
household picks in Configure never reach the model as numbers. Each node
takes one reading and the state kept in memory, and returns an event, or
None when nothing happened:

* load_state.py:    an appliance meter       -> started / stopped
* supply_state.py:  a whole-house or phase meter -> more than the known loads explain
* voltage_state.py: a voltage sensor         -> out of range / back in range
* plug_state.py:    a plug's own meter       -> near its rating / back to normal

roles.py says what a meter is for, units.py reads it in watts or volts, and
observe.py turns an event into the Observation the other stages work with.
No node here imports Home Assistant.
"""
