"""SmartPage runtime mapping tests."""

from __future__ import annotations

import asyncio

from src.core.mapping import (
    MappingConflictError,
    MappingNotFoundError,
    SemanticTarget,
    build_runtime_mapping,
    translate_action_label_to_method_name,
)
from src.core.smart_page import SmartPage


def test_translate_action_label_to_method_name():
    assert translate_action_label_to_method_name("提交") == "submit"
    assert translate_action_label_to_method_name("签章") == "sign"
    assert translate_action_label_to_method_name("预览签章") == "previewSign"


def test_build_runtime_mapping_resolves_dynamic_fieldid_by_label_and_btnsource():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "nodeType": "formItem",
                            "dataField": "payAppAmt",
                            "label": "申请金额",
                            "name": "mb_form_1_payAppAmt",
                        }
                    ],
                }
            ],
            "btnSource": [
                {
                    "label": "提交",
                    "name": "submitAction",
                    "divCode": "btnSubmit",
                    "bVisible": 1,
                    "bEnable": 1,
                }
            ],
        }
    }

    dom_snapshot = {
        "fields": [
            {
                "fieldid": "runtime_field_91827",
                "label_text": "申请金额",
                "tag_name": "input",
                "container_fieldids": ["runtime_field_91827"],
            }
        ],
        "actions": [
            {
                "fieldid": "runtime_btn_5521",
                "text": "提交",
                "tag_name": "button",
            }
        ],
    }

    mapping = build_runtime_mapping([{"payload": payload, "source": "fixture"}], dom_snapshot)

    field_item = mapping.get_field("申请金额")
    assert field_item.fieldid == "runtime_field_91827"

    action_item = mapping.get_action_by_label("提交")
    assert action_item.fieldid == "runtime_btn_5521"
    assert action_item.method_name == "submit"


def test_build_runtime_mapping_raises_when_action_mapping_is_not_unique():
    payload = {
        "data": {
            "btnSource": [
                {
                    "label": "提交",
                    "name": "submitAction",
                    "divCode": "btnSubmit",
                    "bVisible": 1,
                    "bEnable": 1,
                }
            ]
        }
    }

    dom_snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_1", "text": "提交", "tag_name": "button"},
            {"fieldid": "runtime_btn_2", "text": "提交", "tag_name": "button"},
        ],
    }

    try:
        build_runtime_mapping([{"payload": payload, "source": "fixture"}], dom_snapshot)
    except MappingConflictError:
        return
    raise AssertionError("expected MappingConflictError when action mapping is not unique")


def test_build_runtime_mapping_extracts_tabs_and_footer_actions():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "nodeType": "tabs",
                            "name": "LCDTabs",
                            "children": [
                                {
                                    "nodeType": "card",
                                    "divCode": "tab-pmProjectInfo",
                                    "label": "基本信息",
                                }
                            ],
                        },
                        {
                            "nodeType": "toolbar",
                            "label": "按钮工具栏",
                            "children": [
                                {
                                    "nodeType": "leafItem",
                                    "label": "保存",
                                    "name": "YDFButton",
                                    "divCode": "btnSave",
                                    "hide": 0,
                                }
                            ],
                        },
                    ],
                }
            ]
        }
    }

    dom_snapshot = {
        "fields": [],
        "actions": [
            {
                "fieldid": "runtime_btn_save",
                "text": "保存",
                "tag_name": "button",
            }
        ],
        "tabs": [
            {
                "fieldid": "tab-pmProjectInfo_tab",
                "text": "基本信息",
                "node_key": "tab-pmProjectInfo",
                "active": True,
            }
        ],
    }

    mapping = build_runtime_mapping([{"payload": payload, "source": "fixture"}], dom_snapshot)

    tab_item = mapping.get_tab("基本信息")
    assert tab_item.fieldid == "tab-pmProjectInfo_tab"
    assert tab_item.active is True

    footer_action = mapping.get_footer_action("保存")
    assert footer_action.fieldid == "runtime_btn_save"
    assert footer_action.action_role == "footer"


def test_build_runtime_mapping_extracts_sidebar_tabs_without_tab_prefix():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "nodeType": "tabs",
                            "name": "LCDBITabs",
                            "children": [
                                {
                                    "nodeType": "card",
                                    "divCode": "ywzs",
                                    "label": "业务助手",
                                    "children": [
                                        {
                                            "nodeType": "leafItem",
                                            "divCode": "tbzn",
                                            "label": "填报指南",
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ]
        }
    }

    dom_snapshot = {
        "fields": [],
        "actions": [],
        "tabs": [
            {
                "fieldid": "ywzs_tab",
                "text": "业务助手",
                "node_key": "ywzs",
                "active": True,
            }
        ],
    }

    mapping = build_runtime_mapping([{"payload": payload, "source": "fixture"}], dom_snapshot)

    tab_item = mapping.get_tab("业务助手")
    assert tab_item.fieldid == "ywzs_tab"
    assert [item.label for item in mapping.list_tabs()] == ["业务助手"]


def test_build_runtime_mapping_extracts_steps_and_step_actions():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "name": "YDFStepsNext",
                            "children": [
                                {
                                    "label": "待提交",
                                    "stepValue": "submitTab",
                                    "stepcode": "02",
                                    "divCode": "submitTab",
                                },
                                {
                                    "label": "已发送",
                                    "stepValue": "YFSTAB",
                                    "stepcode": "05",
                                    "divCode": "YFSTAB",
                                },
                            ],
                        }
                    ],
                }
            ],
            "statustobtn": [
                {
                    "cCode": "submitTab",
                    "cCondition": 'stepValue == "submitTab"',
                    "btnSource": [
                        {
                            "label": "提交",
                            "name": "submitAction",
                            "divCode": "btnSubmit",
                            "bVisible": 1,
                            "bEnable": 1,
                        }
                    ],
                },
                {
                    "cCode": "YFSTAB",
                    "cCondition": 'stepValue == "YFSTAB"',
                    "btnSource": [
                        {
                            "label": "状态查询",
                            "name": "statusQueryAction",
                            "divCode": "btnStatusQuery",
                            "bVisible": 1,
                            "bEnable": 1,
                        }
                    ],
                },
            ],
        }
    }

    dom_snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_submit", "text": "提交", "tag_name": "button"},
        ],
        "steps": [
            {
                "fieldid": "runtime_step_submit",
                "text": "待提交",
                "node_key": "submitTab",
                "active": True,
            },
            {
                "fieldid": "runtime_step_sent",
                "text": "已发送",
                "node_key": "YFSTAB",
                "active": False,
            },
        ],
    }

    mapping = build_runtime_mapping([{"payload": payload, "source": "fixture"}], dom_snapshot)

    current_step = mapping.get_current_step()
    assert current_step is not None
    assert current_step.label == "待提交"
    assert current_step.step_value == "submitTab"
    assert mapping.get_step("submitTab").fieldid == "runtime_step_submit"
    assert [item.label for item in mapping.list_actions_for_step()] == ["提交"]
    assert mapping.resolve_action("提交").fieldid == "runtime_btn_submit"


def test_build_runtime_mapping_skips_runtime_hidden_actions():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "nodeType": "toolbar",
                            "label": "按钮工具栏",
                            "children": [
                                {
                                    "nodeType": "leafItem",
                                    "label": "保存",
                                    "name": "YDFButton",
                                    "divCode": "saveBtn",
                                    "hide": 0,
                                },
                                {
                                    "nodeType": "leafItem",
                                    "label": "保存并新增",
                                    "name": "YDFButton",
                                    "divCode": "saveAddBtn",
                                    "hide": 0,
                                },
                            ],
                        }
                    ],
                }
            ]
        }
    }

    dom_snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_save", "text": "保存", "tag_name": "button"},
        ],
    }

    mapping = build_runtime_mapping([{"payload": payload, "source": "fixture"}], dom_snapshot)

    assert mapping.get_action_by_label("保存").fieldid == "runtime_btn_save"
    try:
        mapping.get_action_by_label("保存并新增")
    except MappingNotFoundError:
        pass
    else:
        raise AssertionError("expected hidden runtime action to be absent from mapping")


def test_build_runtime_mapping_filters_row_dependent_variants_without_row_context():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "name": "YDFStepsNext",
                            "children": [
                                {
                                    "label": "待提交",
                                    "stepValue": "submitTab",
                                    "stepcode": "02",
                                    "divCode": "submitTab",
                                }
                            ],
                        }
                    ],
                }
            ],
            "statustobtn": [
                {
                    "cCode": "submitTab",
                    "cCondition": {
                        "items": [
                            {
                                "l": {"code": "stepValue"},
                                "op": {"code": "=="},
                                "r": {"code": "submitTab"},
                            }
                        ]
                    },
                    "btnSource": [
                        {
                            "label": "提交",
                            "name": "submitAction",
                            "divCode": "btnSubmit",
                            "bVisible": 1,
                            "bEnable": 1,
                        }
                    ],
                },
                {
                    "cCode": "freezeTab",
                    "cCondition": {
                        "items": [
                            {
                                "l": {"code": "stepValue"},
                                "op": {"code": "=="},
                                "r": {"code": "submitTab"},
                            },
                            {
                                "l": {"code": "bg_table.billStatus"},
                                "op": {"code": "in"},
                                "r": {"code": "53"},
                            },
                        ]
                    },
                    "btnSource": [
                        {
                            "label": "撤回",
                            "name": "cancelAction",
                            "divCode": "btnCancel",
                            "bVisible": 1,
                            "bEnable": 1,
                        }
                    ],
                },
            ],
        }
    }

    dom_snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_submit", "text": "提交", "tag_name": "button"},
            {"fieldid": "runtime_btn_cancel", "text": "撤回", "tag_name": "button"},
        ],
        "steps": [
            {
                "fieldid": "runtime_step_submit",
                "text": "待提交",
                "node_key": "submitTab",
                "active": True,
            }
        ],
    }

    mapping = build_runtime_mapping([{"payload": payload, "source": "fixture"}], dom_snapshot)

    assert [item.label for item in mapping.list_actions_for_step()] == ["提交"]
    assert [item.label for item in mapping.list_actions_for_step(row_context={"bg_table.billStatus": "53"})] == [
        "提交",
        "撤回",
    ]
    assert mapping.resolve_action("撤回", row_context={"bg_table.billStatus": "53"}).fieldid == "runtime_btn_cancel"


class _FakeLocator:
    def __init__(self, page, selector: str, visible_selectors: set[str]):
        self.page = page
        self.selector = selector
        self.visible_selectors = visible_selectors

    async def count(self):
        return 1 if self.selector in self.visible_selectors else 0

    def nth(self, index: int):
        _ = index
        return self

    async def is_visible(self):
        return self.selector in self.visible_selectors

    async def click(self, timeout: int = 0):
        _ = timeout
        self.page.clicked_selectors.append(self.selector)

    async def fill(self, value: str, timeout: int = 0):
        _ = timeout
        self.page.filled.append((self.selector, value))

    async def evaluate(self, script: str):
        if "tagName" in script:
            return "input"
        return None

    async def select_option(self, **kwargs):
        self.page.filled.append((self.selector, str(kwargs)))


class _FakeResponse:
    def __init__(self, payload, url: str = "https://example.test/api/matchingTemplate"):
        self._payload = payload
        self.url = url
        self.request = type("Request", (), {"resource_type": "xhr"})()

    async def json(self):
        return self._payload


class _FakePage:
    def __init__(self):
        self.handlers = {}
        self.visible_selectors: set[str] = set()
        self.clicked_selectors: list[str] = []
        self.filled: list[tuple[str, str]] = []

    def on(self, event: str, handler):
        self.handlers[event] = handler

    def remove_listener(self, event: str, handler):
        if self.handlers.get(event) == handler:
            del self.handlers[event]

    def locator(self, selector: str):
        return _FakeLocator(self, selector, self.visible_selectors)

    async def wait_for_load_state(self, state: str):
        _ = state
        return None


class _TestSmartPage(SmartPage):
    def __init__(self, page, snapshot):
        super().__init__(page)
        self._snapshot = snapshot

    async def sync(self):
        await self.executor.wait_ready()
        schema_entries = [
            {
                "payload": entry.payload,
                "source": entry.source,
                "url": entry.url,
            }
            for entry in self.capture.get_entries()
        ]
        self.mapping = build_runtime_mapping(schema_entries, dom_snapshot=self._snapshot)
        self._mount_action_methods()
        return self.mapping


def test_smart_page_raises_on_conflicting_btnsource_actions():
    payload = {
        "data": {
            "btnSource": [
                {
                    "label": "提交",
                    "name": "submitAction",
                    "divCode": "btnSubmit",
                    "bVisible": 1,
                    "bEnable": 1,
                },
                {
                    "label": "提交",
                    "name": "submitAction2",
                    "divCode": "btnSubmit2",
                    "bVisible": 1,
                    "bEnable": 1,
                },
            ]
        }
    }

    snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_submit", "text": "提交", "tag_name": "button"},
            {"fieldid": "runtime_btn_submit_2", "text": "提交", "tag_name": "button"},
        ],
    }

    page = _FakePage()
    page.visible_selectors.add('[fieldid="runtime_btn_submit"]')
    page.visible_selectors.add('[fieldid="runtime_btn_submit_2"]')
    smart_page = _TestSmartPage(page, snapshot)

    async def run():
        await smart_page.capture_response(_FakeResponse(payload, url="https://example.test/api/btnSource"))
        try:
            await smart_page.sync()
        except MappingConflictError:
            return "conflict"
        return "ok"

    result = asyncio.run(run())
    assert result == "conflict"


def test_smart_page_generates_unique_method_suffixes():
    payload = {
        "data": {
            "btnSource": [
                {
                    "label": "提交",
                    "name": "submitAction",
                    "divCode": "btnSubmit",
                    "bVisible": 1,
                    "bEnable": 1,
                },
                {
                    "label": "submit",
                    "name": "submitAsciiAction",
                    "divCode": "btnSubmitAscii",
                    "bVisible": 1,
                    "bEnable": 1,
                },
            ]
        }
    }

    snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_submit", "text": "提交", "tag_name": "button"},
            {"fieldid": "runtime_btn_submit_ascii", "text": "submit", "tag_name": "button"},
        ],
    }

    page = _FakePage()
    page.visible_selectors.add('[fieldid="runtime_btn_submit"]')
    page.visible_selectors.add('[fieldid="runtime_btn_submit_ascii"]')
    smart_page = _TestSmartPage(page, snapshot)

    async def run():
        await smart_page.capture_response(_FakeResponse(payload, url="https://example.test/api/btnSource"))
        await smart_page.sync()
        assert callable(getattr(smart_page, "submit"))
        assert callable(getattr(smart_page, "submit2"))
        await smart_page.submit()
        await smart_page.submit2()

    asyncio.run(run())

    assert page.clicked_selectors == [
        '[fieldid="runtime_btn_submit"]',
        '[fieldid="runtime_btn_submit_ascii"]',
    ]


def test_smart_page_supports_switch_tab_and_footer_action():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "nodeType": "tabs",
                            "name": "LCDTabs",
                            "children": [
                                {
                                    "nodeType": "card",
                                    "divCode": "tab-pmProjectInfo",
                                    "label": "基本信息",
                                }
                            ],
                        },
                        {
                            "nodeType": "toolbar",
                            "label": "按钮工具栏",
                            "children": [
                                {
                                    "nodeType": "leafItem",
                                    "label": "保存",
                                    "name": "YDFButton",
                                    "divCode": "btnSave",
                                    "hide": 0,
                                }
                            ],
                        },
                    ],
                }
            ]
        }
    }

    snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_save", "text": "保存", "tag_name": "button"},
        ],
        "tabs": [
            {
                "fieldid": "tab-pmProjectInfo_tab",
                "text": "基本信息",
                "node_key": "tab-pmProjectInfo",
                "active": True,
            }
        ],
    }

    page = _FakePage()
    page.visible_selectors.add('[fieldid="runtime_btn_save"]')
    page.visible_selectors.add('[fieldid="tab-pmProjectInfo_tab"]')
    smart_page = _TestSmartPage(page, snapshot)

    async def run():
        await smart_page.capture_response(_FakeResponse(payload))
        await smart_page.sync()
        await smart_page.switch_tab("基本信息")
        await smart_page.click_footer_action("保存")

    asyncio.run(run())

    assert page.clicked_selectors == [
        '[fieldid="tab-pmProjectInfo_tab"]',
        '[fieldid="runtime_btn_save"]',
    ]


def test_smart_page_footer_action_does_not_reresolve_same_label_step_action():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "name": "YDFStepsNext",
                            "children": [
                                {
                                    "label": "待提交",
                                    "stepValue": "submitTab",
                                    "stepcode": "02",
                                    "divCode": "submitTab",
                                }
                            ],
                        },
                        {
                            "nodeType": "toolbar",
                            "label": "按钮工具栏",
                            "children": [
                                {
                                    "nodeType": "leafItem",
                                    "label": "保存",
                                    "name": "saveFooterAction",
                                    "divCode": "btnSaveFooter",
                                    "hide": 0,
                                }
                            ],
                        },
                    ],
                }
            ],
            "statustobtn": [
                {
                    "cCode": "submitTab",
                    "cCondition": 'stepValue == "submitTab"',
                    "btnSource": [
                        {
                            "label": "保存",
                            "name": "saveStepAction",
                            "divCode": "btnSaveStep",
                            "bVisible": 1,
                            "bEnable": 1,
                        }
                    ],
                }
            ],
        }
    }

    snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "btnSaveFooter", "text": "保存", "tag_name": "button"},
            {"fieldid": "btnSaveStep", "text": "保存", "tag_name": "button"},
        ],
        "steps": [
            {
                "fieldid": "runtime_step_submit",
                "text": "待提交",
                "node_key": "submitTab",
                "active": True,
            }
        ],
    }

    page = _FakePage()
    page.visible_selectors.add('[fieldid="btnSaveFooter"]')
    page.visible_selectors.add('[fieldid="btnSaveStep"]')
    page.visible_selectors.add('[fieldid="runtime_step_submit"]')
    smart_page = _TestSmartPage(page, snapshot)

    async def run():
        await smart_page.capture_response(_FakeResponse(payload))
        await smart_page.sync()
        await smart_page.click_footer_action("保存")

    asyncio.run(run())

    assert page.clicked_selectors == ['[fieldid="btnSaveFooter"]']


def test_smart_page_supports_switch_step():
    payload = {
        "data": {
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "name": "YDFStepsNext",
                            "children": [
                                {
                                    "label": "待提交",
                                    "stepValue": "submitTab",
                                    "stepcode": "02",
                                    "divCode": "submitTab",
                                }
                            ],
                        }
                    ],
                }
            ],
            "statustobtn": [
                {
                    "cCode": "submitTab",
                    "cCondition": 'stepValue == "submitTab"',
                    "btnSource": [
                        {
                            "label": "提交",
                            "name": "submitAction",
                            "divCode": "btnSubmit",
                            "bVisible": 1,
                            "bEnable": 1,
                        }
                    ],
                }
            ],
        }
    }

    snapshot = {
        "fields": [],
        "actions": [
            {"fieldid": "runtime_btn_submit", "text": "提交", "tag_name": "button"},
        ],
        "steps": [
            {
                "fieldid": "runtime_step_submit",
                "text": "待提交",
                "node_key": "submitTab",
                "active": True,
            }
        ],
    }

    page = _FakePage()
    page.visible_selectors.add('[fieldid="runtime_btn_submit"]')
    page.visible_selectors.add('[fieldid="runtime_step_submit"]')
    smart_page = _TestSmartPage(page, snapshot)

    async def run():
        await smart_page.capture_response(_FakeResponse(payload))
        await smart_page.sync()
        await smart_page.switch_step("待提交")
        await smart_page.click_by_label("提交")

    asyncio.run(run())

    assert page.clicked_selectors == [
        '[fieldid="runtime_step_submit"]',
        '[fieldid="runtime_btn_submit"]',
    ]


def test_runtime_mapping_describes_semantic_action_behavior_and_reasoning():
    payload = {
        "data": {
            "btnSource": [
                {
                    "label": "新增",
                    "name": "createAction",
                    "divCode": "xz",
                    "bVisible": 1,
                    "bEnable": 1,
                }
            ]
        }
    }

    snapshot = {
        "fields": [],
        "actions": [
            {
                "fieldid": "xz",
                "text": "新增",
                "tag_name": "button",
                "role": "button",
                "class_name": "wui-button wui-dropdown-trigger wui-button-primary",
            }
        ],
    }

    mapping = build_runtime_mapping([{"payload": payload, "source": "fixture"}], snapshot)

    target = mapping.describe_action("新增")

    assert isinstance(target, SemanticTarget)
    assert target.behavior_type == "dropdown_trigger"
    assert any("matched runtime fieldid" in reason for reason in target.reasoning)
    assert any("detected behavior: dropdown_trigger" == reason for reason in target.reasoning)


def test_smart_page_records_semantic_execution_decisions():
    payload = {
        "data": {
            "btnSource": [
                {
                    "label": "提交",
                    "name": "submitAction",
                    "divCode": "btnSubmit",
                    "bVisible": 1,
                    "bEnable": 1,
                }
            ],
            "uidata": [
                {
                    "nodeType": "page",
                    "children": [
                        {
                            "nodeType": "formItem",
                            "dataField": "payAppAmt",
                            "label": "申请金额",
                            "name": "mb_form_1_payAppAmt",
                        }
                    ],
                }
            ],
        }
    }

    snapshot = {
        "fields": [
            {
                "fieldid": "runtime_field_91827",
                "label_text": "申请金额",
                "tag_name": "input",
                "input_type": "text",
                "role": "",
                "class_name": "wui-input",
                "host_tag_name": "div",
                "container_fieldids": ["runtime_field_91827"],
            }
        ],
        "actions": [
            {"fieldid": "runtime_btn_submit", "text": "提交", "tag_name": "button", "role": "button", "class_name": "wui-button"},
        ],
    }

    page = _FakePage()
    page.visible_selectors.add('[fieldid="runtime_btn_submit"]')
    page.visible_selectors.add('input[fieldid="runtime_field_91827"]')
    smart_page = _TestSmartPage(page, snapshot)

    async def run():
        await smart_page.capture_response(_FakeResponse(payload))
        await smart_page.sync()
        await smart_page.fill("申请金额", "3.67")
        await smart_page.click_by_label("提交")

    asyncio.run(run())

    decisions = smart_page.get_decision_log()
    assert [decision.intent for decision in decisions] == ["fill", "click"]
    assert decisions[0].contract == "input"
    assert decisions[1].contract == "direct_action"
    assert any("matched runtime fieldid" in reason for reason in decisions[1].reasoning)
