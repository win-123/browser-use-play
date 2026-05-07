"""通用单据录入引擎。"""

from __future__ import annotations

from typing import Optional

from .form_auto_filler import FormAutoFiller
from .form_blueprint import FormBlueprint, FormField


class GenericFormEngine:
    """基于配置和页面模板驱动的通用表单引擎。"""

    def __init__(self, page, modal, blueprint: FormBlueprint, *, smart_page=None):
        self.page = page
        self.modal = modal
        self.blueprint = blueprint
        self.filler = FormAutoFiller(
            page,
            modal,
            dropdown_order=self._build_dropdown_order(),
            smart_page=smart_page,
        )

    async def fill_and_save(self, values: Optional[dict[str, object]] = None) -> dict:
        """填充整个表单并点击保存。"""
        values = values or {}
        current_section = None
        filled_fields: list[str] = []

        print('1. 填充表单字段...')
        for field in self.blueprint.fields:
            resolved_value = field.resolved_value(values)
            if resolved_value in [None, '']:
                continue

            if field.section and field.section != current_section:
                await self.filler.activate_section(field.section)
                current_section = field.section

            success = await self._fill_field(field, resolved_value)
            if success:
                filled_fields.append(field.data_field)

        print('3. 保存...')
        saved = await self.filler.save(
            button_name=self.blueprint.save_button_name,
            button_div_code=self.blueprint.save_button_div_code,
        )

        return {
            'success': saved,
            'filled_fields': sorted(filled_fields),
            'dropdown_fields': sorted(
                field.data_field
                for field in self.blueprint.fields
                if field.input_type in {'select', 'tree_select', 'tree_modal_select'}
            ),
        }

    async def _fill_field(self, field: FormField, value: object) -> bool:
        if field.input_type in {'select', 'tree_select'}:
            return await self.filler.select_dropdown_by_value(
                field.data_field,
                self._normalize_dropdown_strategy(value),
            )

        if field.input_type == 'tree_modal_select':
            return await self.filler.select_modal_by_value(
                field.data_field,
                self._normalize_modal_value(value),
            )

        if field.input_type == 'switch':
            return await self.filler.set_switch(field.data_field, bool(value))

        return await self.filler.fill_field(field.data_field, value)

    def _normalize_dropdown_strategy(self, value: object) -> str:
        if value is None or value == '':
            return 'first'

        text = str(value)
        if text == 'first':
            return 'first'
        if text.startswith(('prefix:', 'value:', 'keyword:')):
            return text
        return f'value:{text}'

    def _normalize_modal_value(self, value: object) -> str:
        if value is None or value == '':
            return 'first'
        return str(value)

    def _build_dropdown_order(self) -> list[tuple[str, str]]:
        """按蓝图字段顺序构建下拉类字段的默认策略。"""
        order: list[tuple[str, str]] = []
        for field in self.blueprint.fields:
            if field.input_type not in {'select', 'tree_select'}:
                continue
            order.append(
                (
                    field.data_field,
                    self._normalize_dropdown_strategy(field.default_value),
                )
            )
        return order
