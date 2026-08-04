# Transcript Search Test Script

This test script traces the entire flow of searching for transcript PDF files.

## How to Run

### 1. Start the backend server (if not already running)

In one terminal:
```bash
cd backend
python main.py
```

Wait until you see:
```
✅ All systems operational
```

### 2. Run the test script

In another terminal:
```bash
cd backend
venv/bin/python test_transcript_search.py
```

## What the Test Does

1. **Sends a chat request** with prompt: "list all transcript pdf files in downloads folder"
2. **Traces the LLM plan generation**:
   - Shows the generated plan with all steps
   - Displays tool names, arguments, and dependencies
3. **Approves and executes the plan**
4. **Traces execution results**:
   - Shows success/failure for each step
   - Displays returned data from each tool
   - Highlights any errors
5. **Provides detailed analysis**:
   - Why steps failed (if any)
   - What data was returned
   - Whether files were found

## Expected Output

You'll see color-coded output:
- 🔵 **Blue (INFO)**: General information
- 🟢 **Green (SUCCESS)**: Successful operations
- 🔴 **Red (ERROR)**: Errors and failures
- 🟡 **Yellow (WARN)**: Warnings
- 🟣 **Magenta (TRACE)**: Detailed trace data

## What to Look For

### If the search works:
```
✅ TEST PASSED: All steps completed successfully
Found N transcript PDF files:
  📄 Transcript_Rahul.pdf
  📄 Transcript_Rahul-1.pdf
```

### If the search fails:
The test will show:
- Which step failed
- The exact error message
- What data was returned (if any)
- Whether it's a permission issue, tool issue, or pattern matching issue

## Common Issues

### Issue: "Found 0 files"
**Cause**: Pattern matching failed (case sensitivity or wrong pattern)
**Look for**: The exact glob pattern used in the plan
**Solution**: Check if the pattern matches your actual filenames

### Issue: "Permission denied"
**Cause**: Downloads folder not in allowed_paths
**Look for**: Error message containing "Policy denied"
**Solution**: Add ~/Downloads to allowed_paths in config.yaml

### Issue: "Tool returned success but data is empty"
**Cause**: The tool executed but found no matches
**Look for**: `success: true` but `data: []`
**Solution**: Check the actual file names vs. the search pattern
