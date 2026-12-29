// Screen helpers for the ai-bench test program

// Fill the first screen page with spaces
clear_screen:
        lda #$20
        ldx #0
!loop:  sta $0400,x
        dex
        bne !loop-
        rts

// Show the three score digits in the top left corner
draw_score:
        ldx #2
!loop:  lda score_digits,x
        sta $0400,x
        dex
        bpl !loop-
        rts

score_digits:
        .byte 1, 2, 3
