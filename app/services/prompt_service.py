from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PromptVersion
from app.schemas import PromptVersionCreate
from app.services.prompt_templates import DEFAULT_PROMPT_TEMPLATE, PROMPT_TEMPLATE_V2


class PromptService:
    def list_prompts(self, db: Session) -> list[PromptVersion]:
        return list(db.scalars(select(PromptVersion).order_by(PromptVersion.created_at.desc())).all())

    def get_prompt(self, db: Session, prompt_id: int) -> PromptVersion | None:
        return db.get(PromptVersion, prompt_id)

    def create_prompt(self, db: Session, payload: PromptVersionCreate) -> PromptVersion:
        prompt = PromptVersion(**payload.model_dump())
        if payload.is_active:
            self._deactivate_all(db)
        db.add(prompt)
        db.commit()
        db.refresh(prompt)
        return prompt

    def update_prompt(self, db: Session, prompt_id: int, payload: PromptVersionCreate) -> PromptVersion:
        prompt = self.get_prompt(db, prompt_id)
        if prompt is None:
            raise ValueError("提示词版本不存在")
        if payload.is_active:
            self._deactivate_all(db)
        for key, value in payload.model_dump().items():
            setattr(prompt, key, value)
        db.commit()
        db.refresh(prompt)
        return prompt

    def activate_prompt(self, db: Session, prompt_id: int) -> PromptVersion:
        prompt = self.get_prompt(db, prompt_id)
        if prompt is None:
            raise ValueError("提示词版本不存在")
        self._deactivate_all(db)
        prompt.is_active = True
        prompt.status = "active"
        db.commit()
        db.refresh(prompt)
        return prompt

    def archive_prompt(self, db: Session, prompt_id: int) -> PromptVersion:
        prompt = self.get_prompt(db, prompt_id)
        if prompt is None:
            raise ValueError("提示词版本不存在")
        prompt.status = "archived"
        prompt.is_active = False
        db.commit()
        db.refresh(prompt)
        return prompt

    def delete_prompt(self, db: Session, prompt_id: int) -> None:
        prompt = self.get_prompt(db, prompt_id)
        if prompt is None:
            raise ValueError("提示词版本不存在")
        if prompt.is_active:
            raise ValueError("启用中的提示词不能删除，请先切换到其他版本")
        if prompt.reports:
            raise ValueError("该提示词已关联分析报告，不能删除")
        if prompt.batches:
            raise ValueError("该提示词已关联批量任务，不能删除")
        db.delete(prompt)
        db.commit()

    def ensure_default_prompt(self, db: Session) -> PromptVersion:
        existing = db.scalar(select(PromptVersion).where(PromptVersion.version == "v1.0.0"))
        if not existing:
            existing = PromptVersion(
                version="v1.0.0",
                name="默认单轮对抗性真相挖掘",
                template=DEFAULT_PROMPT_TEMPLATE,
                model_name="deepseek-v4-pro",
                temperature=0.1,
                top_p=1.0,
                max_tokens=128000,
                web_search=True,
                deep_think=True,
                status="active",
                is_active=True,
            )
            db.add(existing)
            db.commit()
            db.refresh(existing)
        else:
            changed = False
            if existing.name != "默认单轮对抗性真相挖掘":
                existing.name = "默认单轮对抗性真相挖掘"
                changed = True
            if existing.template != DEFAULT_PROMPT_TEMPLATE:
                existing.template = DEFAULT_PROMPT_TEMPLATE
                changed = True
            if existing.model_name != "deepseek-v4-pro":
                existing.model_name = "deepseek-v4-pro"
                changed = True
            if existing.temperature != 0.1:
                existing.temperature = 0.1
                changed = True
            if existing.top_p != 1.0:
                existing.top_p = 1.0
                changed = True
            if existing.max_tokens != 128000:
                existing.max_tokens = 128000
                changed = True
            if existing.web_search is not True:
                existing.web_search = True
                changed = True
            if existing.deep_think is not True:
                existing.deep_think = True
                changed = True
            if changed:
                db.commit()
                db.refresh(existing)

        # 创建 v2.0.0 对抗性 9 链框架（如果已存在则跳过）
        if not db.scalar(select(PromptVersion).where(PromptVersion.version == "v2.0.0")):
            v2 = PromptVersion(
                version="v2.0.0",
                name="对抗性 9 链深度分析框架",
                template=PROMPT_TEMPLATE_V2,
                model_name="deepseek-reasoner",
                temperature=0.3,
                top_p=1.0,
                max_tokens=16384,
                web_search=True,
                deep_think=True,
                status="draft",
                is_active=False,
            )
            db.add(v2)
            db.commit()

        return existing

    def _deactivate_all(self, db: Session) -> None:
        for prompt in db.scalars(select(PromptVersion)).all():
            prompt.is_active = False
            if prompt.status == "active":
                prompt.status = "draft"
