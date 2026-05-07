"""CLI 入口"""

import argparse
import asyncio
import os
import sys

# 添加项目路径
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.core.flow_orchestrator import FlowOrchestrator
from src.parser.instruction_parser import InstructionParser


def main():
    """CLI 主入口"""
    parser = argparse.ArgumentParser(
        description='SaaS/ERP审批流程自动化工具',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python3 main.py "用户A 录入普通转账 用户B审核"
  python3 main.py "录入审核"
  python3 main.py --parse "A录入 金额50000 B审核"
        """
    )

    parser.add_argument(
        'command',
        nargs='?',
        default='录入审核',
        help='自然语言指令'
    )

    parser.add_argument(
        '--parse',
        action='store_true',
        help='仅解析指令，不执行'
    )

    parser.add_argument(
        '--natural-case',
        action='store_true',
        help='按自然语言测试场景执行'
    )

    parser.add_argument(
        '--parse-natural-case',
        action='store_true',
        help='仅解析自然语言测试场景，不执行'
    )

    parser.add_argument(
        '--env',
        default='dev',
        help='指定环境 (dev/test/uat)'
    )

    parser.add_argument(
        '--headless',
        action='store_true',
        help='无头模式运行浏览器'
    )

    args = parser.parse_args()

    config_path = os.path.join(PROJECT_ROOT, 'config')

    if args.parse_natural_case:
        from tests.payment_transfer_natural_case import parse_payment_transfer_natural_case

        scenario = parse_payment_transfer_natural_case(args.command)
        print("=== 自然场景解析结果 ===")
        scenario_payload = scenario.to_dict()
        records = scenario_payload.pop("records", [])
        for key, value in scenario_payload.items():
            print(f"{key}: {value}")
        print("records:")
        for index, record in enumerate(records, start=1):
            print(f"  {index}. amount={record.get('amount')} summary={record.get('summary')} finish_action={record.get('finish_action')}")
        return

    if args.natural_case:
        from tests.payment_transfer_natural_case import run_payment_transfer_natural_case_sync

        print(f"执行自然场景: {args.command}")
        result = run_payment_transfer_natural_case_sync(
            args.command,
            config_path=config_path,
        )
        print("\n=== 执行结果 ===")
        print(f"成功: {result['success']}")
        print(f"截图目录: {result['screenshot_dir']}")
        print("场景解析:")
        scenario_payload = dict(result["scenario"])
        records = scenario_payload.pop("records", [])
        for key, value in scenario_payload.items():
            print(f"  {key}: {value}")
        print("  records:")
        for index, record in enumerate(records, start=1):
            print(
                f"    {index}. amount={record.get('amount')} "
                f"summary={record.get('summary')} finish_action={record.get('finish_action')}"
            )
        print("执行步骤:")
        for index, step in enumerate(result["results"], start=1):
            status = "成功" if step.get("ok") else "失败"
            print(f"  {index}. {status}: {step.get('step')}")
            if step.get("msg"):
                print(f"     {step['msg']}")
        return

    if args.parse:
        # 仅解析
        instruction_parser = InstructionParser(config_path)
        debug = instruction_parser.parse_to_debug(args.command)

        print("=== 解析结果 ===")
        print(f"原始指令: {debug['original']}")
        print(f"规范化: {debug['normalized']}")
        print(f"分割: {debug['parts']}")
        print(f"解析后指令:")
        for i, inst in enumerate(debug['final']):
            print(f"  {i+1}. {inst}")
        return

    # 执行流程
    print(f"执行指令: {args.command}")
    print("初始化流程编排器...")

    env_overrides = {}
    if args.headless:
        env_overrides['headless'] = True

    orchestrator = FlowOrchestrator(
        config_path,
        env_overrides=env_overrides,
    )

    print("开始执行...")

    result = asyncio.run(orchestrator.run_flow(args.command))

    print("\n=== 执行结果 ===")
    if result['success']:
        print(f"✅ 流程执行成功")
        print(f"数据编号: {result.get('data_id', 'N/A')}")
        print(f"执行步骤: {len(result['steps'])} 个")

        for i, step in enumerate(result['steps']):
            print(f"  {i+1}. {'成功' if step.get('success') else '失败'}")

    else:
        print(f"❌ 流程执行失败")
        print(f"错误: {result.get('error', '未知错误')}")

        if result['steps']:
            print("执行步骤:")
            for i, step in enumerate(result['steps']):
                status = '成功' if step.get('success') else '失败'
                print(f"  {i+1}. {status}: {step.get('action', step.get('business', ''))}")


if __name__ == '__main__':
    main()
