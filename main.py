import argparse
import json
import math
import os
import random
import statistics
import time
from collections import Counter
from pathlib import Path

import requests


BASE_URL = "https://wordle-api.we4shakthi.in"
WORDS_FILE = Path(__file__).with_name("words.txt")
STATE_FILE = Path(__file__).with_name(".wordle_bot.json")
MAX_GUESSES = 6
TIMEOUT = 20


def load_words(path=WORDS_FILE):
    """Load and validate the five-letter answer/guess list."""
    with open(path, "r", encoding="utf-8") as file:
        words = sorted({
            line.strip().lower()
            for line in file
            if len(line.strip()) == 5 and line.strip().isalpha()
        })

    if not words:
        raise ValueError(f"No five-letter words found in {path}")

    return words


def get_feedback(guess, answer):
    """Return Wordle feedback using R, Y and G, including repeated letters."""
    result = ["R"] * 5
    remaining = Counter()

    for i in range(5):
        if guess[i] == answer[i]:
            result[i] = "G"
        else:
            remaining[answer[i]] += 1

    for i in range(5):
        if result[i] == "G":
            continue
        if remaining[guess[i]] > 0:
            result[i] = "Y"
            remaining[guess[i]] -= 1

    return "".join(result)


def filter_candidates(candidates, guess, feedback):
    """Keep only words that could produce the received feedback."""
    return [
        word for word in candidates
        if get_feedback(guess, word) == feedback
    ]


def choose_guess(candidates, all_words, guessed):
    """
    Choose a useful guess from the remaining candidates.

    The score uses letter frequencies in each position and rewards words
    containing different letters. This is fast enough for 1,000 games.
    """
    if len(candidates) == 1:
        return candidates[0]

    position_counts = [Counter(word[i] for word in candidates) for i in range(5)]
    total = len(candidates)

    best_word = None
    best_score = -1

    # Prefer possible answers. This avoids spending a turn on an unlikely
    # probe word and keeps the implementation efficient for large word lists.
    for word in candidates:
        score = sum(position_counts[i][letter] / total for i, letter in enumerate(word))
        score += len(set(word)) * 0.015

        if word not in guessed and score > best_score:
            best_score = score
            best_word = word

    if best_word is not None:
        return best_word

    for word in all_words:
        if word not in guessed:
            return word

    raise RuntimeError("No unused guess is available.")


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_state(state):
    STATE_FILE.write_text(
        json.dumps(state, indent=2),
        encoding="utf-8"
    )


def create_session(state, name):
    """Restore the registered bot and its cookie, or register it once."""
    session = requests.Session()
    session.headers.update({"Content-Type": "application/json"})

    saved_cookies = state.get("cookies", {})
    for cookie_name, cookie_value in saved_cookies.items():
        session.cookies.set(cookie_name, cookie_value)

    bot_id = state.get("id")

    if not bot_id:
        response = session.post(
            f"{BASE_URL}/register",
            json={"mode": "wordle", "name": name},
            timeout=TIMEOUT
        )
        response.raise_for_status()
        data = response.json()

        bot_id = data.get("id") or data.get("ID")
        if not bot_id:
            raise RuntimeError(f"Registration response did not contain an id: {data}")

        state["id"] = bot_id
        state["cookies"] = requests.utils.dict_from_cookiejar(session.cookies)
        save_state(state)
        print(f"Registered bot: {bot_id}")

    return session, bot_id


def extract_feedback(data):
    """Read the R/Y/G feedback string from common JSON response formats."""
    if isinstance(data, str):
        value = data.strip().upper()
        if len(value) == 5 and set(value) <= {"R", "Y", "G"}:
            return value

    if isinstance(data, dict):
        for key in ("feedback", "result", "pattern", "guess_result"):
            if key in data:
                found = extract_feedback(data[key])
                if found:
                    return found

        for value in data.values():
            found = extract_feedback(value)
            if found:
                return found

    if isinstance(data, list):
        for value in data:
            found = extract_feedback(value)
            if found:
                return found

    raise RuntimeError(f"Could not find a five-character R/Y/G feedback in: {data}")


def start_game(session, bot_id):
    response = session.post(
        f"{BASE_URL}/create",
        json={"id": bot_id, "overwrite": True},
        timeout=TIMEOUT
    )
    response.raise_for_status()
    return response.json() if response.content else {}


def submit_guess(session, bot_id, guess):
    response = session.post(
        f"{BASE_URL}/guess",
        json={"id": bot_id, "guess": guess},
        timeout=TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def play_game(session, bot_id, words, max_guesses=MAX_GUESSES, verbose=False):
    start_game(session, bot_id)

    candidates = words[:]
    guessed = []
    for attempt in range(1, max_guesses + 1):
        guess = choose_guess(candidates, words, set(guessed))
        guessed.append(guess)

        data = submit_guess(session, bot_id, guess)
        feedback = extract_feedback(data)

        if verbose:
            print(f"  Guess {attempt}: {guess} -> {feedback}")

        if feedback == "GGGGG":
            return True, attempt

        candidates = filter_candidates(candidates, guess, feedback)

        if not candidates:
            raise RuntimeError(
                "No possible answer remains. Check the word list and API feedback."
            )

    return False, max_guesses


def run_games(session, bot_id, words, number_of_games, verbose=False):
    wins = 0
    guess_counts = []
    winning_guess_counts = []
    started = time.time()

    for game_number in range(1, number_of_games + 1):
        won, guesses = play_game(session, bot_id, words, verbose=verbose)

        if won:
            wins += 1
            winning_guess_counts.append(guesses)
        guess_counts.append(guesses)

        if verbose or game_number % 25 == 0 or game_number == number_of_games:
            print(
                f"Game {game_number}/{number_of_games}: "
                f"{'WON' if won else 'LOST'} in {guesses} guesses | "
                f"Wins: {wins}"
            )

    elapsed = time.time() - started
    average_guesses = statistics.mean(guess_counts) if guess_counts else 0

    print("\n========== BOT STATISTICS ==========")
    print(f"Games played       : {number_of_games}")
    print(f"Games won          : {wins}")
    print(f"Games lost         : {number_of_games - wins}")
    print(f"Win rate           : {wins / number_of_games * 100:.2f}%")
    print(f"Average guesses    : {average_guesses:.2f}")
    if winning_guess_counts:
        print(f"Avg. guesses in wins: {statistics.mean(winning_guess_counts):.2f}")
    print(f"Total time         : {elapsed:.1f} seconds")
    print("====================================")


def main():
    parser = argparse.ArgumentParser(
        description="Wordle-solving bot for the We4Shakthi Wordle API"
    )
    parser.add_argument("--name", default="Wordle Solver Bot",
                        help="Name used when registering the bot")
    parser.add_argument("--games", type=int, default=1000,
                        help="Number of games to play (default: 1000)")
    parser.add_argument("--max-guesses", type=int, default=MAX_GUESSES,
                        help="Maximum guesses allowed per game (default: 6)")
    parser.add_argument("--verbose", action="store_true",
                        help="Print every guess and its feedback")
    args = parser.parse_args()

    if args.games < 1 or args.max_guesses < 1:
        parser.error("--games and --max-guesses must be positive")

    words = load_words()
    print(f"Loaded {len(words)} unique five-letter words.")

    state = load_state()
    session, bot_id = create_session(state, args.name)

    try:
        run_games(
            session,
            bot_id,
            words,
            args.games,
            verbose=args.verbose
        )
    except requests.RequestException as error:
        print(f"\nAPI/network error: {error}")
        print("Your bot ID and registration cookie are saved for the next run.")
        raise
    except (RuntimeError, ValueError) as error:
        print(f"\nBot error: {error}")
        raise


if __name__ == "__main__":
    main()
