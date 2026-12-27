"""Phase D remaining wiring note.

The live bind is in desktop.screen_observation_lifecycle.ScreenObservationSessionStore.__init__,
which calls bind_executor_allowlists() so desktop.executor uses desktop.local_allowlist
every time the Windows executor starts a screen session.
"""
