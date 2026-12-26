"""Chat with PRISM in the terminal. See prism/chat.py for the options."""
import sys

sys.dont_write_bytecode = True

from prism.chat import main

if __name__ == "__main__":
    main()
