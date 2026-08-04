#!/usr/bin/env python3
"""
Test script to trace the entire flow of a transcript search request.
Sends a prompt to the backend and logs every step in detail.
"""

import asyncio
import json
import sys
import aiohttp
from datetime import datetime


BASE_URL = "http://localhost:8000"
PROMPT = "list all transcript pdf files in downloads folder"


def log(message, level="INFO"):
    """Pretty print log messages with timestamp"""
    timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    colors = {
        "INFO": "\033[94m",     # Blue
        "SUCCESS": "\033[92m",   # Green
        "ERROR": "\033[91m",     # Red
        "WARN": "\033[93m",      # Yellow
        "TRACE": "\033[95m",     # Magenta
    }
    reset = "\033[0m"
    color = colors.get(level, "")
    print(f"{color}[{timestamp}] {level:7s}{reset} {message}")


def pretty_json(data, indent=2):
    """Pretty print JSON with syntax highlighting"""
    return json.dumps(data, indent=indent, ensure_ascii=False)


async def test_transcript_search():
    """Test the transcript search flow end-to-end"""
    
    log("=" * 80, "INFO")
    log("AEGIS Backend Test - Transcript PDF Search", "INFO")
    log("=" * 80, "INFO")
    log(f"Prompt: '{PROMPT}'", "INFO")
    log("", "INFO")
    
    async with aiohttp.ClientSession() as session:
        
        # ═══════════════════════════════════════════════════════════════
        # Step 1: Send chat request to generate plan
        # ═══════════════════════════════════════════════════════════════
        log("Step 1: Sending chat request to /api/chat", "INFO")
        log("-" * 80, "TRACE")
        
        chat_payload = {"message": PROMPT}
        log(f"Request payload:\n{pretty_json(chat_payload)}", "TRACE")
        
        try:
            async with session.post(
                f"{BASE_URL}/api/chat",
                json=chat_payload,
                timeout=aiohttp.ClientTimeout(total=120)
            ) as resp:
                response_status = resp.status
                response_text = await resp.text()
                
                log(f"Response status: {response_status}", "TRACE")
                log(f"Response headers: {dict(resp.headers)}", "TRACE")
                
                if response_status != 200:
                    log(f"❌ Chat request failed with status {response_status}", "ERROR")
                    log(f"Response body:\n{response_text}", "ERROR")
                    return
                
                try:
                    response_data = json.loads(response_text)
                except json.JSONDecodeError as e:
                    log(f"❌ Failed to parse JSON response: {e}", "ERROR")
                    log(f"Raw response:\n{response_text}", "ERROR")
                    return
                
                log(f"✅ Received response", "SUCCESS")
                log(f"Full response:\n{pretty_json(response_data)}", "TRACE")
                log("", "INFO")
                
                # Extract task_id and plan
                task_id = response_data.get("task_id")
                plan = response_data.get("plan", {})
                
                if not task_id:
                    log("❌ No task_id in response", "ERROR")
                    return
                
                if not plan:
                    log("❌ No plan in response", "ERROR")
                    return
                
                log(f"Task ID: {task_id}", "INFO")
                log(f"Plan goal: {plan.get('goal', 'N/A')}", "INFO")
                log(f"Plan summary: {plan.get('summary', 'N/A')}", "INFO")
                log(f"Number of steps: {len(plan.get('steps', []))}", "INFO")
                log("", "INFO")
                
                # Analyze the plan
                log("Plan Analysis:", "INFO")
                log("-" * 80, "TRACE")
                steps = plan.get("steps", [])
                for i, step in enumerate(steps):
                    log(f"  Step {i}:", "INFO")
                    log(f"    Tool: {step.get('tool')}", "TRACE")
                    log(f"    Args: {pretty_json(step.get('args', {}))}", "TRACE")
                    log(f"    Result key: {step.get('result_key', 'N/A')}", "TRACE")
                    log(f"    Depends on: {step.get('depends_on', [])}", "TRACE")
                log("", "INFO")
        
        except asyncio.TimeoutError:
            log("❌ Request timed out after 120 seconds", "ERROR")
            return
        except Exception as e:
            log(f"❌ Unexpected error during chat request: {e}", "ERROR")
            import traceback
            log(traceback.format_exc(), "ERROR")
            return
        
        # ═══════════════════════════════════════════════════════════════
        # Step 2: Approve and execute the plan
        # ═══════════════════════════════════════════════════════════════
        log("Step 2: Approving and executing plan", "INFO")
        log("-" * 80, "TRACE")
        
        approve_payload = {
            "task_id": task_id,
            "approved": True
        }
        log(f"Approve payload:\n{pretty_json(approve_payload)}", "TRACE")
        
        try:
            async with session.post(
                f"{BASE_URL}/api/approve",
                json=approve_payload,
                timeout=aiohttp.ClientTimeout(total=120)
            ) as resp:
                exec_status = resp.status
                exec_text = await resp.text()
                
                log(f"Execution response status: {exec_status}", "TRACE")
                
                if exec_status != 200:
                    log(f"❌ Execution failed with status {exec_status}", "ERROR")
                    log(f"Response:\n{exec_text}", "ERROR")
                    return
                
                try:
                    exec_data = json.loads(exec_text)
                except json.JSONDecodeError as e:
                    log(f"❌ Failed to parse execution response: {e}", "ERROR")
                    log(f"Raw response:\n{exec_text}", "ERROR")
                    return
                
                log(f"✅ Execution completed", "SUCCESS")
                log(f"Full execution report:\n{pretty_json(exec_data)}", "TRACE")
                log("", "INFO")
                
                # Analyze execution report
                log("Execution Report Analysis:", "INFO")
                log("=" * 80, "INFO")
                
                report = exec_data.get("report", {})
                log(f"Status: {report.get('status')}", "INFO")
                log(f"Total steps: {report.get('total_steps')}", "INFO")
                log(f"Completed steps: {report.get('completed_steps')}", "SUCCESS" if report.get('completed_steps') else "ERROR")
                log(f"Failed steps: {report.get('failed_steps')}", "ERROR" if report.get('failed_steps') else "INFO")
                log(f"Duration: {report.get('duration_seconds', 0):.2f}s", "INFO")
                log(f"Files affected: {report.get('total_files_affected', 0)}", "INFO")
                log("", "INFO")
                
                # Detailed step results
                if report.get('steps'):
                    log("Step-by-Step Results:", "INFO")
                    log("-" * 80, "TRACE")
                    for step_result in report['steps']:
                        step_idx = step_result.get('step_index')
                        tool_name = step_result.get('tool')
                        status = step_result.get('status')
                        message = step_result.get('message', '')
                        error = step_result.get('error', '')
                        data = step_result.get('data')
                        
                        status_symbol = "✅" if status == "completed" else "❌"
                        log_level = "SUCCESS" if status == "completed" else "ERROR"
                        
                        log(f"{status_symbol} Step {step_idx}: {tool_name}", log_level)
                        log(f"  Status: {status}", "TRACE")
                        if message:
                            log(f"  Message: {message}", "TRACE")
                        if error:
                            log(f"  Error: {error}", "ERROR")
                        
                        if data:
                            if isinstance(data, list):
                                log(f"  Results: {len(data)} items", "TRACE")
                                if len(data) > 0:
                                    log(f"  First 3 results:", "TRACE")
                                    for item in data[:3]:
                                        if isinstance(item, dict):
                                            path = item.get('path', item.get('name', str(item)))
                                            size = item.get('size', 0)
                                            log(f"    - {path} ({size} bytes)", "TRACE")
                                        else:
                                            log(f"    - {item}", "TRACE")
                                    if len(data) > 3:
                                        log(f"    ... and {len(data) - 3} more", "TRACE")
                                else:
                                    log(f"  ⚠️  No results returned (empty list)", "WARN")
                            else:
                                log(f"  Data:\n{pretty_json(data, indent=4)}", "TRACE")
                        else:
                            log(f"  ⚠️  No data returned", "WARN")
                        log("", "INFO")
                
                # Errors
                if report.get('errors'):
                    log("Errors:", "ERROR")
                    log("-" * 80, "ERROR")
                    for error in report['errors']:
                        log(f"  Step {error.get('step')}: {error.get('error')}", "ERROR")
                    log("", "INFO")
                
                # Final summary
                log("=" * 80, "INFO")
                if report.get('completed_steps') == report.get('total_steps') and not report.get('errors'):
                    log("✅ TEST PASSED: All steps completed successfully", "SUCCESS")
                    
                    # Show final results
                    if report.get('steps'):
                        last_step = report['steps'][-1]
                        if last_step.get('data'):
                            log("", "INFO")
                            log("Final Results:", "SUCCESS")
                            log("-" * 80, "SUCCESS")
                            data = last_step['data']
                            if isinstance(data, list) and len(data) > 0:
                                log(f"Found {len(data)} transcript PDF files:", "SUCCESS")
                                for item in data:
                                    if isinstance(item, dict):
                                        log(f"  📄 {item.get('name', 'unknown')}", "SUCCESS")
                                        log(f"     Path: {item.get('path', 'N/A')}", "TRACE")
                                        log(f"     Size: {item.get('size', 0)} bytes", "TRACE")
                            elif isinstance(data, list):
                                log("⚠️  Search completed but found 0 files", "WARN")
                else:
                    log("❌ TEST FAILED: Execution had errors or incomplete steps", "ERROR")
                log("=" * 80, "INFO")
        
        except asyncio.TimeoutError:
            log("❌ Execution timed out after 120 seconds", "ERROR")
            return
        except Exception as e:
            log(f"❌ Unexpected error during execution: {e}", "ERROR")
            import traceback
            log(traceback.format_exc(), "ERROR")
            return


if __name__ == "__main__":
    try:
        asyncio.run(test_transcript_search())
    except KeyboardInterrupt:
        log("Test interrupted by user", "WARN")
        sys.exit(1)
    except Exception as e:
        log(f"Fatal error: {e}", "ERROR")
        import traceback
        log(traceback.format_exc(), "ERROR")
        sys.exit(1)
