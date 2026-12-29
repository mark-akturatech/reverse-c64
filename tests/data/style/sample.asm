.filenamespace sample
//---------------------------------------------------------------------------------------------------------------------
// A small file in the house style, with one of each fault the checks find.
//---------------------------------------------------------------------------------------------------------------------
.segment Code

.const MAX_ICONS = 8
.const maxSquares = 81

// 6100
// Moves every icon one square to the right.
// Requires:
// - X: number of icons
// Sets:
// - `data__icon_col_list`: each column plus one
// Preserves:
// - Y
move_icons:
!loop:
    inc data__icon_col_list,x // the next square of this icon
    dex
    bpl !loop-
    // the loop above ends here and runs into the next routine

draw_icons:
    ldx #MAX_ICONS
!loop:
    lda data__icon_col_list,x // the column of this icon, counted from the left edge of the board, which the draw loop below turns into a screen offset
    sta $0400,x // copy it at $0400
    dex
    bne !loop+
    bne !loop++
!loop:
    sei // disable interrupts
    rts

// 6200
// Sets:
// - A
// Requires:
// - X
check_piece:
    lda #$00
    rts

// 6300
// Column of each icon on the board.
data__icon_col_list: .byte $00, $00, $00
prt__piece_list: .byte $00
