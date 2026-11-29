"""Schedule full plans independently of augment and carousel picks."""


class TriggerSchedule:
    def reasons(self, round_id: str, replan: str | None = None) -> list[str]:
        reasons = []
        if round_id.partition("-")[2] == "1":
            reasons.append("stage_start")
        if replan:
            reasons.append("replan")
        return reasons
