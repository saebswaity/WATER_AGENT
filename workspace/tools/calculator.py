import sys
import json

def calculate(expression):
    try:
        # Using a limited scope for safety
        result = eval(expression, {"__builtins__": None}, {})
        return {"result": result}
    except Exception as e:
        return {"error": str(e)}

if __name__ == "__main__":
    input_data = json.loads(sys.stdin.read())
    expr = input_data.get("expression", "")
    print(json.dumps(calculate(expr)))
