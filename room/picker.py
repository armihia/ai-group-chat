import tkinter as tk
from tkinter import filedialog

if __name__ == "__main__":
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    print(filedialog.askdirectory(parent=root, title="选择本地项目目录", mustexist=True), flush=True)
    root.destroy()
