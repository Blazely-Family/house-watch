"""Layout stage: the house as a map of places and the ways between them.

The household writes the layout as text (one block per place, one exit per
line). read_layout.py turns it into a map, ways.py finds the ways to walk
between two doors, sentence.py says what that means for one opening, and
match.py ties the sensor names in the text to entities. Nothing in this
folder imports Home Assistant or the rest of House Watch, so it can be
lifted out and used on its own.
"""
