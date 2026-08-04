#!/bin/bash
# Verification script for fixes

echo "🔍 Verifying fixes..."
echo ""

# Check 1: Backend reload configuration
echo "✓ Check 1: Backend reload configuration"
if grep -q "reload_dirs=" backend/main.py; then
    echo "  ✅ reload_dirs is configured (only watches code directories)"
else
    echo "  ❌ reload_dirs not found"
fi
echo ""

# Check 2: Report card CSS
echo "✓ Check 2: Report card CSS with overflow"
if grep -q "max-height: 600px" frontend/styles.css && grep -A 2 "\.report-card {" frontend/styles.css | grep -q "overflow-y: auto"; then
    echo "  ✅ report-card has max-height and overflow-y: auto"
else
    echo "  ❌ report-card overflow not configured"
fi
echo ""

# Check 3: Results table CSS
echo "✓ Check 3: Results table CSS with overflow"
if grep -q "\.results-table-wrap {" frontend/styles.css; then
    echo "  ✅ results-table-wrap styling exists"
else
    echo "  ❌ results-table-wrap styling missing"
fi
echo ""

echo "📋 Manual verification steps:"
echo ""
echo "1. Restart backend:"
echo "   cd backend && python main.py"
echo ""
echo "2. Watch backend console - should NOT see constant 'watchfiles' messages"
echo ""
echo "3. Hard refresh browser (Ctrl+Shift+R)"
echo ""
echo "4. Send query: 'list all transcript pdf files in downloads folder'"
echo ""
echo "5. Verify execution report box is scrollable (height limited to 600px)"
echo ""
echo "✅ If all checks pass and manual tests work, both issues are fixed!"
