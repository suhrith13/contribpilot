def call_with_retry(function, attempts=3):
    for _ in range(attempts):
        try:
            return function()
        except ValueError:
            pass
