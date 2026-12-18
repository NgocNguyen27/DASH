"""Run from the project root with python -B -m review.scout_check."""
import json
from collections import Counter
from pathlib import Path
from draft_room.analysis.game_patterns import LANE_GROUPS, paired_rows, baselines, lane_matchup, jungle_summary, scoped, route_forecast
from draft_room.analysis.macro_strategy import comparable_drafts


class Names:
    @staticmethod
    def name(cid):
        return cid


def main():
    rows = json.loads(Path(".draft-room/grid-macro-scouting.json").read_text(encoding="utf8"))["rows"]
    pairs = paired_rows(rows)
    cut = "2026-01-24"
    train = [(a,b) for a,b in pairs if a["day"] < cut]
    test = [(a,b) for a,b in pairs if a["day"] >= cut and a["side"] == "blue"]
    assert not ({a["game"].split(":")[0] for a,b in train} & {a["game"].split(":")[0] for a,b in test})
    jungle = [r["profile"]["jungle"] for r,_ in pairs if "jungle" in r["profile"]]
    print("Jungle profiles, missing first visit, observed late", len(jungle),
          sum("firstLaneAt" not in j for j in jungle), jungle_summary(jungle)["styles"]["late"])
    print("Training games, test games", len(train)//2, len(test))
    base = baselines(train)
    baseline = base["jungle"]["lanes"].most_common(1)[0][0]
    print("Most frequent training lane", baseline)
    counts = Counter()
    for a,b in test:
        for side in (a,b):
            roles = side["roles"]
            refs = comparable_drafts([r for r,_ in train], side["picks"],
                                     {cid:role for role,cid in roles.items()}, Names)
            counts["sides with references"] += bool(refs)
            counts["sides with >=3 references"] += len(refs)>=3
            js,scope,_ = scoped(train,side["team"],lambda r:r["roles"]["Jungle"]==roles["Jungle"],
                              lambda r:r["profile"].get("jungle"))
            counts["jungle scope",scope]+=1
            if js:
                lanes = jungle_summary(js)["lanes"]
                if lanes:
                    lane,hits = lanes.most_common(1)[0]
                    counts["first lane without majority"] += hits*2<=len(js)
                    actual = side["profile"].get("jungle",{}).get("firstLane")
                    if actual:
                        predicted, scores = route_forecast(js, base["jungle"])
                        counts["adjusted argmax correct"] += max(scores, key=scores.get) == actual
                        if predicted:
                            counts["calls"] += 1
                            counts["calls correct"] += predicted == actual
                            counts["old correct on calls"] += lane == actual
                            counts["mid correct on calls"] += baseline == actual
                        counts["observed first lane"]+=1
                        counts["correct first lane"]+=actual==lane
                        counts["baseline first lane"]+=actual==baseline
                        counts[scope,"observed"]+=1
                        counts[scope,"correct"]+=actual==lane
                        counts[scope,"baseline"]+=actual==baseline
        for group in LANE_GROUPS:
            card = lane_matchup(train,base,group,a["roles"],b["roles"],Names)
            source = card["source"]
            counts[source,"total"]+=1
            if card["verdict"] not in ("advantage","disadvantage"):
                continue
            roles = ("Mid",) if card["label"]=="Mid lane" else group["gold"]
            gold = [a["profile"]["lanes"][role].get("gold15") for role in roles]
            if None in gold or not sum(gold):
                continue
            if card.get("planEligible"):
                counts["eligible"] += 1
                counts["eligible correct"] += (sum(gold)>0)==(card["verdict"]=="advantage")
            counts[source,"directional"]+=1
            counts[source,"correct"]+=(sum(gold)>0)==(card["verdict"]=="advantage")
    for k,v in counts.items():
        print(k,v)


if __name__ == "__main__":
    main()
