"""通用表单元数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


SUPPORTED_TEMPLATE_INPUT_TYPES = {
    'text',
    'number',
    'textarea',
    'select',
    'tree_select',
    'tree_modal_select',
    'switch',
    'date',
    'month',
}


@dataclass
class FormField:
    """单个表单字段定义。"""

    name: str
    data_field: str
    input_type: str
    required: bool = False
    default_value: Optional[object] = None
    options: list[str] = field(default_factory=list)
    section: str = ''
    page_label: str = ''
    page_name: str = ''
    nullable: Optional[bool] = None

    def resolved_value(self, overrides: dict[str, object]) -> Optional[object]:
        """优先用传入值，否则回退到模板默认值。"""
        if self.name in overrides:
            return overrides[self.name]

        if self.data_field in overrides:
            return overrides[self.data_field]

        if self.default_value == 'current_month':
            return datetime.now().strftime('%Y-%m')

        return self.default_value


@dataclass
class FormBlueprint:
    """单据表单蓝图。"""

    business_type: str
    display_name: str
    menu_target: str
    entry_button_name: str
    save_button_name: str = '保存'
    save_button_div_code: Optional[str] = None
    submit_button_name: Optional[str] = None
    fields: list[FormField] = field(default_factory=list)

    @property
    def field_map(self) -> dict[str, FormField]:
        return {field.data_field: field for field in self.fields}

    @property
    def is_template_driven_ready(self) -> bool:
        if not self.fields:
            return False

        return all(
            field.data_field and field.input_type in SUPPORTED_TEMPLATE_INPUT_TYPES
            for field in self.fields
        )


def build_form_blueprint(
    business_type: str,
    template: dict,
    page_template: Optional[dict] = None,
) -> FormBlueprint:
    """从业务模板和页面模板构建通用表单蓝图。"""
    detail_form = (page_template or {}).get('detailForm', {})
    page_fields = detail_form.get('formItems') or (page_template or {}).get('formItems') or []
    page_field_map = {
        item.get('dataField'): item
        for item in page_fields
        if item.get('dataField')
    }

    menu_config = template.get('menu', {})
    actions = template.get('actions', {})
    save_config = actions.get('save', {})
    submit_config = actions.get('submit', {})

    blueprint_fields: list[FormField] = []
    for element in template.get('elements', []):
        data_field = element.get('data_field') or ''
        page_info = page_field_map.get(data_field, {})
        blueprint_fields.append(
            FormField(
                name=element['name'],
                data_field=data_field,
                input_type=element.get('input_type', 'text'),
                required=element.get('required', False),
                default_value=element.get('default_value'),
                options=element.get('options', []),
                section=element.get('section', ''),
                page_label=page_info.get('label', ''),
                page_name=page_info.get('name', ''),
                nullable=page_info.get('nullable'),
            )
        )

    return FormBlueprint(
        business_type=business_type,
        display_name=template.get('display_name', business_type),
        menu_target=menu_config.get('path') or menu_config.get('name', ''),
        entry_button_name=((template.get('entry') or {}).get('button') or {}).get('name', '新增'),
        save_button_name=save_config.get('button_name', '保存'),
        save_button_div_code=save_config.get('button_div_code'),
        submit_button_name=submit_config.get('button_name'),
        fields=blueprint_fields,
    )
