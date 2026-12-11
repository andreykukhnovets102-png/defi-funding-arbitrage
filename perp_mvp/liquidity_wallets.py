"""Dispatch the tape simulator's fills and settlements through Fractal entities."""
from dataclasses import dataclass
from datetime import UTC, datetime

from fractal.core.base import (Action, ActionToTake, BaseEntity, BaseStrategy,
                               BaseStrategyParams, GlobalState, InternalState,
                               NamedEntity, Observation)


@dataclass
class Cash(InternalState):
    amount: float = 4750.


class VenueCash(BaseEntity[GlobalState, Cash]):
    def _initialize_states(self):
        self._global_state = GlobalState()
        self._internal_state = Cash()

    def update_state(self, state):
        self._global_state = state

    @property
    def balance(self):
        return self.internal_state.amount

    def action_fill(self, notional, fee):
        self.internal_state.amount -= fee
        self.record_execution('fill', notional, fee)

    def action_settle(self, amount):
        self.internal_state.amount += amount


@dataclass
class Parameters(BaseStrategyParams):
    venues: tuple[str, str]


class TapeWallets(BaseStrategy[Parameters]):
    """Keep each venue cash balance independent and timestamp every action."""
    def set_up(self):
        for venue in self._params.venues:
            self.register_entity(NamedEntity(venue,VenueCash()))
        self.actions = []

    def predict(self):
        return self.actions

    def __getitem__(self, index):
        if index>=len(self._params.venues):
            raise IndexError(index)
        return self.get_entity(self._params.venues[index]).balance

    def apply(self, index, action, t, **args):
        venues = self._params.venues
        self.actions = [ActionToTake(venues[index], Action(action,args))]
        self.step(Observation(datetime.fromtimestamp(t/1000,UTC),{v:GlobalState() for v in venues}))
