from abc import abstractmethod, ABC
from typing import List, Tuple, Dict

import attrs
import numpy as np
from attrs import define

from utils.custom_types import IconSet

Line = List[int]


@define
class PayoutEstimate:
    payout: float
    free_games: int = 0
    multiplier_2x: int = 0
    multiplier_3x: int = 0
    mystery_multiplier_count: int = 0
    next_round_column_replace_bonus: Dict[int, int] = attrs.field(factory=dict)  # Change column [key] to [value] next round
    scatter_doubler: bool = False

    @classmethod
    def no_reward(cls) -> 'PayoutEstimate':
        return PayoutEstimate(payout=0)

    def __add__(self, other: 'PayoutEstimate') -> 'PayoutEstimate':
        return PayoutEstimate(
            payout=self.payout + other.payout,
            free_games=self.free_games + other.free_games,
            multiplier_2x=self.multiplier_2x + other.multiplier_2x,
            multiplier_3x=self.multiplier_3x + other.multiplier_3x,
            mystery_multiplier_count=self.mystery_multiplier_count + other.mystery_multiplier_count,
            next_round_column_replace_bonus=self.next_round_column_replace_bonus | other.next_round_column_replace_bonus,
            scatter_doubler=self.scatter_doubler | other.scatter_doubler
        )


@define(kw_only=True)
class Rule(ABC):
    symbol_index: int
    payout: float
    free_games_bonus: int = 0
    multiplier_2x_bonus: int = 0
    multiplier_3x_bonus: int = 0
    mystery_multiplier_count: int = 0
    next_round_column_replace_bonus: Dict[int, int] = attrs.field(factory=dict)
    scatter_doubler: bool = False

    @abstractmethod
    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        pass

    def scores_every_line(self) -> bool:
        """ This rule scores on every line, instead of a global payout. """
        return True

    def only_this_can_score(self) -> bool:
        """ Only this rule can score on this line. """
        return False

    def is_second_pass_rule(self) -> bool:
        """ Certain rules trigger a second scoring pass. This is computed after the first normal scoring pass. """
        return False

    def get_payout(self):
        return PayoutEstimate(payout=self.payout,
                              free_games=self.free_games_bonus,
                              multiplier_2x=self.multiplier_2x_bonus,
                              multiplier_3x=self.multiplier_3x_bonus,
                              mystery_multiplier_count=self.mystery_multiplier_count,
                              next_round_column_replace_bonus=self.next_round_column_replace_bonus,
                              scatter_doubler=self.scatter_doubler)


@define(kw_only=True)
class MatchLeftRule(Rule):
    num_matches: int = -1
    wild_symbol: int = -1

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        icon_set = icon_set.copy()
        if self.wild_symbol != -1:
            # Wild substitution is only allowed if the symbol actually exists in the line
            if self.symbol_index in icon_set[np.array(line), np.arange(len(line))]:
                icon_set = np.where(icon_set == self.wild_symbol, self.symbol_index, icon_set)

        symbols = icon_set[np.array(line), np.arange(len(line))]
        next_differs = (self.num_matches == len(symbols) or symbols[self.num_matches] != self.symbol_index)
        if np.all(symbols[:self.num_matches] == self.symbol_index) and next_differs:
            print(f"Matched rule {self}, iconset: {icon_set}, line: {line}, payout: {self.get_payout()}")
            return self.get_payout()
        return PayoutEstimate.no_reward()


@define(kw_only=True)
class MatchLeftWithWildBonusRule(MatchLeftRule):
    wild_multiplier: float = 1.0

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        match_left_payout = super().calculate_payout(icon_set, line)
        symbols = icon_set[np.array(line), np.arange(len(line))]

        wild_used = np.isin(self.wild_symbol, symbols)
        if wild_used:
            return PayoutEstimate(match_left_payout.payout * self.wild_multiplier)
        return match_left_payout


@define(kw_only=True)
class MatchLeftWithBlockBonus(MatchLeftRule):
    block_bonuses: Tuple[int, int, int]  # Bonus for block of 3, 4, 5

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        assert icon_set.shape[1] == 5  # Only works for 5 column games

        match_left_payout = super().calculate_payout(icon_set, line)

        multiplier = 1
        if np.all(icon_set == self.symbol_index):
            multiplier = self.block_bonuses[2]
        elif np.all(icon_set[:, :4] == self.symbol_index):
            multiplier = self.block_bonuses[1]
        elif np.all(icon_set[:, :3] == self.symbol_index):
            multiplier = self.block_bonuses[0]

        return PayoutEstimate(match_left_payout.payout * multiplier)


@define(kw_only=True)
class ExistsInEveryReelRule(Rule):
    symbol_indices: List[int]
    wild_symbol: int = -1

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        icon_set = icon_set.copy()

        # Treat wilds as matching all valid symbols
        if self.wild_symbol != -1:
            for idx in self.symbol_indices:
                icon_set = np.where(icon_set == self.wild_symbol, idx, icon_set)

        # Check each column (reel)
        for col in range(icon_set.shape[1]):
            if not np.any(np.isin(icon_set[:, col], self.symbol_indices)):
                return PayoutEstimate.no_reward()

        print(f"Matched rule {self}, iconset: {icon_set}, payout: {self.get_payout()}")
        return self.get_payout()

    def scores_every_line(self) -> bool:
        return False


@define(kw_only=True)
class ExistsInAnyReelRule(Rule):
    triggers_after_other_rules: bool = True

    def is_second_pass_rule(self) -> bool:
        return self.triggers_after_other_rules

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        if np.any(icon_set == self.symbol_index):
            return self.get_payout()
        return PayoutEstimate.no_reward()


@define(kw_only=True)
class MatchAnyWithPostScoringColumnReplaceRule(Rule):
    num_matches: int = -1
    wild_symbol: int = -1
    scores_anywhere: bool = True  # If true, e.g. X O X X O scores 3 Xs

    def is_second_pass_rule(self) -> bool:
        return True

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        # Identify columns with symbol, replace entire columns with the symbol_index
        icon_set = icon_set.copy()
        replace_cols = np.any(icon_set == self.symbol_index, axis=0)
        icon_set[:, replace_cols] = self.symbol_index

        symbols = icon_set[np.array(line), np.arange(len(line))]
        if self.scores_anywhere:
            if sum(symbols == self.symbol_index) == self.num_matches:
                return self.get_payout()
        else:
            for start in range(len(symbols) - self.num_matches + 1):
                window = symbols[start:start + self.num_matches]
                matches = [(s == self.symbol_index or s == self.wild_symbol) for s in window]

                if not all(matches):
                    continue

                # Check if it's *exactly* num_matches (no continuation before/after)
                before_ok = (start == 0 or symbols[start - 1] not in (self.symbol_index, self.wild_symbol))
                after_ok = (start + self.num_matches == len(symbols) or symbols[start + self.num_matches] not in (self.symbol_index, self.wild_symbol))

                if before_ok and after_ok:
                    print(f"Matched rule {self}, iconset: {icon_set}, line: {line}, payout: {self.get_payout()}")
                    return self.get_payout()

        return PayoutEstimate.no_reward()


@define(kw_only=True)
class MatchLeftOrRightWithWildColumnRule(Rule):
    num_matches: int = -1
    wild_symbol: int = -1
    special_wild_symbol: int = -1  # This one doesn't replace a column but counts as a match

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        if self.wild_symbol != -1:
            icon_set = icon_set.copy()
            # Identify wild columns, replace entire wild columns with the symbol_index
            wild_cols = np.any(icon_set == self.wild_symbol, axis=0)
            special_wild_cols = np.any(icon_set == self.special_wild_symbol, axis=0)
            self.next_round_column_replace_bonus = {i: self.special_wild_symbol for i in np.where(wild_cols)[0]}
            icon_set[:, wild_cols] = self.symbol_index
            icon_set[:, special_wild_cols] = self.symbol_index

        symbols = icon_set[np.array(line), np.arange(len(line))]
        # Match left
        next_differs = (self.num_matches == len(symbols) or symbols[self.num_matches] != self.symbol_index)
        if np.all(symbols[:self.num_matches] == self.symbol_index) and next_differs:
            print(f"Matched rule {self}, iconset: {icon_set}, line: {line}, payout: {self.get_payout()}")
            return self.get_payout()

        # Match right
        next_differs = (self.num_matches == len(symbols) or symbols[len(symbols) - self.num_matches - 1] != self.symbol_index)
        if np.all(symbols[-self.num_matches:] == self.symbol_index) and next_differs:
            print(f"Matched rule {self}, iconset: {icon_set}, line: {line}, payout: {self.get_payout()}")
            return self.get_payout()

        no_payout_with_potential_bonus = PayoutEstimate.no_reward()
        no_payout_with_potential_bonus.next_round_column_replace_bonus = self.next_round_column_replace_bonus
        return no_payout_with_potential_bonus


@define(kw_only=True)
class MatchAnyPositionWithWildBonusRule(Rule):
    num_matches: int = -1
    wild_symbol: int = -1
    multiplier: int = 1

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        symbols = icon_set[np.array(line), np.arange(len(line))]
        for start in range(len(symbols) - self.num_matches + 1):
            window = symbols[start:start + self.num_matches]
            matches = [(s == self.symbol_index or s == self.wild_symbol) for s in window]

            if not all(matches):
                continue

            # Check if it's *exactly* num_matches (no continuation before/after)
            before_ok = (start == 0 or symbols[start - 1] not in (self.symbol_index, self.wild_symbol))
            after_ok = (start + self.num_matches == len(symbols) or symbols[start + self.num_matches] not in (self.symbol_index, self.wild_symbol))

            if before_ok and after_ok:
                used_wild = any(s == self.wild_symbol for s in window)
                payout = self.get_payout()
                if used_wild:
                    payout.payout *= self.multiplier
                # payout.mystery_multiplier_count = 1 if used_wild else 0
                print(f"Matched rule {self}, symbols: {symbols}, used wild: {used_wild}, payout: {payout}")
                return payout

        return PayoutEstimate.no_reward()


@define(kw_only=True)
class FixedConfigurationRule(Rule):
    expected_icon_set: IconSet

    def calculate_payout(self, icon_set: IconSet, line: Line):
        if np.all(icon_set == self.expected_icon_set):
            return self.get_payout()
        return PayoutEstimate.no_reward()

    def only_this_can_score(self) -> bool:
        return True


@define(kw_only=True)
class AllSameRule(Rule):
    def calculate_payout(self, icon_set: IconSet, line: Line):
        if np.all(icon_set == self.symbol_index):
            return self.get_payout()
        return PayoutEstimate.no_reward()

    def only_this_can_score(self) -> bool:
        return True


@define(kw_only=True)
class ScatterRule(Rule):
    num_matches: int

    def calculate_payout(self, icon_set: IconSet, line: Line):
        if np.sum(icon_set == self.symbol_index) == self.num_matches:
            return self.get_payout()
        return PayoutEstimate.no_reward()

    def scores_every_line(self) -> bool:
        return False


@define(kw_only=True)
class ScatterRuleWithBlockBonus(ScatterRule):
    block_bonuses: Tuple[int, int, int]  # Bonus for block of 3, 4, 5

    def calculate_payout(self, icon_set: IconSet, line: Line) -> PayoutEstimate:
        assert icon_set.shape[1] == 5  # Only works for 5 column games

        scatter_payout = super().calculate_payout(icon_set, line)

        multiplier = 1
        if np.all(icon_set == icon_set[0, 0]):
            multiplier = self.block_bonuses[2]
        elif np.all(icon_set[:, :4] == icon_set[0, 0]):
            multiplier = self.block_bonuses[1]
        elif np.all(icon_set[:, :3] == icon_set[0, 0]):
            multiplier = self.block_bonuses[0]

        return PayoutEstimate(scatter_payout.payout * multiplier)

@define(kw_only=True)
class Ruleset:
    lines: List[Line]
    rules: List[Rule]
    free_game_payout_multiplier: int = 1
    free_game_bonus_symbol: int = -1
    free_game_bonus_per_symbol: int = 0

    def calculate_payout(self, icon_set: IconSet) -> PayoutEstimate:
        if np.all(icon_set == -1):
            return PayoutEstimate.no_reward()

        total_payout = PayoutEstimate.no_reward()

        # Check special rules
        for rule in [rule for rule in self.rules if rule.only_this_can_score()]:
            special_payout = rule.calculate_payout(icon_set, [])
            if special_payout != PayoutEstimate.no_reward():
                return special_payout

        # For each line, calculate payout (only the best payout for each line counts)
        # We do two passes, since some rules apply after a first pass is computed
        for is_first_pass in [True, False]:
            for i, line in enumerate(self.lines):
                best_payout_amount = 0
                best_payout = PayoutEstimate.no_reward()
                for rule in self.rules:
                    if not rule.scores_every_line():
                        continue
                    if rule.only_this_can_score():
                        continue
                    if is_first_pass and rule.is_second_pass_rule():
                        continue
                    if not is_first_pass and not rule.is_second_pass_rule():
                        continue
                    payout = rule.calculate_payout(icon_set, line)
                    if payout.payout > best_payout_amount or payout.scatter_doubler:
                        best_payout_amount = payout.payout
                        best_payout = payout
                total_payout += best_payout

        for rule in [rule for rule in self.rules if not rule.scores_every_line() and not rule.only_this_can_score()]:
            total_payout += rule.calculate_payout(icon_set, [])
        return total_payout
