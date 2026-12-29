"""In-memory workspaces shared by chats. Each chat owns its history and drafts."""
from dataclasses import dataclass, field
from secrets import token_hex

MODES = ("offline", "retrieve", "rag", "model", "edit")


@dataclass
class Workspace:
    files: dict = field(default_factory=dict)
    name: str = "未导入项目"
    revision: int = 0
    config: object = None
    config_id: str = field(default_factory=lambda: token_hex(16))


@dataclass
class Conversation:
    workspace: Workspace
    mode: str
    id: str = field(default_factory=lambda: token_hex(16))
    title: str = ""
    history: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    patch: dict = field(default_factory=dict)
    active_policy: object = None
    base: int = 0
    version: int = 0
    pending: dict = field(default_factory=dict)

    def summary(self):
        return dict(id=self.id, mode=self.mode, title=self.title or "新对话",
                    project=self.workspace.name, draft=bool(self.patch),waiting=bool(self.pending))

    def recent_runs(self):
        """Small transcript for follow-up comparisons, scoped to this chat."""
        reports=[]
        for row in reversed(self.messages[-5:]):
            for event in reversed((row.get("trace") or {}).get("events",[])):
                if event["title"]!="程序运行":
                    continue
                report=event["details"]
                reports.append({**report,"stdout":report.get("stdout","")[-800:],
                                "stderr":report.get("stderr","")[-400:]})
                if len(reports)==3:
                    return reports[::-1]
        return reports[::-1]

    def record_agent(self, text, result, config, session):
        # Keep one conversation turn and one cumulative trace across all pauses.
        exchanges=[]
        if self.pending:
            prior=self.messages.pop()
            exchanges=prior["exchanges"]
            exchanges.append(dict(question=self.pending["checkpoint"]["question"],reply=text))
            text=prior["q"]
        checkpoint=result.get("checkpoint")
        self.pending={}
        if checkpoint:
            self.pending=dict(checkpoint=checkpoint,revision=self.workspace.revision,
                              config=config,session=session)
        self.record(text,result)
        self.messages[-1]["exchanges"]=exchanges
        if exchanges and result.get("answer"):
            self.history[-1][0]=text+"".join("\n补充："+item["reply"] for item in exchanges)

    def record(self, question, result):
        if question and not self.title:
            self.title=" ".join(question.split())[:32]
        row=dict(q=question, answer=result.get("answer",""), error=result.get("error",""),
                 trace=result.get("trace"), stopped=result.get("events",[]))
        self.messages.append(row)
        # A full trace can include several copies of the repository context.
        if len(self.messages)>5:
            self.messages[-6]["trace"]=None
        if question and not row["error"] and row["answer"]:
            self.history.append([question,row["answer"][:2000]])
            self.history=self.history[-4:]
        self.version+=1


class Conversations:
    def __init__(self, workspace=None):
        self.current=workspace or Workspace()
        self.chats={}

    def get(self, data):
        chat=self.chats.get(data.get("chat"))
        if chat is None:
            raise ValueError("对话已删除，请刷新页面。")
        return chat

    def check(self, data):
        chat=self.get(data)
        if data.get("version")!=chat.version or data.get("revision")!=chat.workspace.revision:
            raise ValueError("对话或工作区已有更新，请重新打开此对话。")
        return chat

    def create(self, mode, workspace):
        if mode not in MODES:
            raise ValueError("请选择有效的对话模式。")
        chat=Conversation(workspace,mode)
        self.chats[chat.id]=chat
        return chat

    def listing(self):
        return [c.summary() for c in reversed(list(self.chats.values()))]
