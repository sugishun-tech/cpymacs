"""Basic face RGB mapping of n3mo/cyberpunk-theme.el 1.22.

Reference: https://github.com/n3mo/cyberpunk-theme.el
The renderer implements these values without a contrast/color alteration pass.
"""
COLORS = [
    0xD3D3D3,  # default foreground
    0x000000,  # default background
    0x8B8989,  # font-lock-comment-face
    0x919191,  # font-lock-preprocessor-face
    0x61CE3C,  # font-lock-string-face
    0x4C83FF,  # font-lock-keyword-face
    0xFF1493,  # font-lock-function-name-face
    0x96CBFE,  # font-lock-constant-face
    0x7F073F,  # region background (preserves token foreground)
    0x333333,  # mode-line background
    0xDCDCCC,  # cursor background
    0x4C83FF,  # font-lock-builtin-face
    0xAFD8AF,  # font-lock-type-face
    0xFF69B4,  # font-lock-variable-name-face
    0xFBDE2D,  # font-lock-doc-face
    0x1A1A1A,  # mode-line-inactive background
    0x4D4D4D,  # mode-line-inactive foreground
    0x4C83FF,  # mode-line foreground and border
    0x61CE3C,  # minibuffer-prompt
    0x9FC59F,  # linum
    0x5F5F5F,  # secondary-selection background for mouse regions
]


def install(api):
    api.set_theme("cyberpunk", COLORS)
