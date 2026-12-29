// The variable and pokes passes (ai-variables, ai-pokes): a tiny game. `start` sets `lives` to
// 3 and `score` and `timer` to 0; the main loop waits for the KERNAL jiffy clock ($A2) to tick,
// steps `score` and `timer`, takes a life every 64 ticks (`DEC lives` / `BEQ over`) and draws
// lives and score on the top screen row. `over` turns the border red and halts. Zero-page $FB is
// scratch in `draw_lives` and `draw_score`, each storing it before reading it (two local webs);
// `shared` is read and written by both draw routines (one web).
BasicUpstart2(start)
start:  lda #3
        sta lives
        lda #0
        sta score
        sta timer
        sta shared
main:   lda $a2
wait:   cmp $a2
        beq wait
        inc score
        inc timer
        lda timer
        and #$3f
        bne show
        dec lives
        beq over
show:   jsr draw_lives
        jsr draw_score
        jmp main
draw_lives:
        lda lives
        sta $fb
        lda $fb
        clc
        adc #$30
        sta $0400
        inc shared
        rts
draw_score:
        lda score
        sta $fb
        lda $fb
        and #$0f
        ora #$30
        sta $0402
        lda shared
        sta $0404
        rts
over:   lda #2
        sta $d020
halt:   jmp halt
lives:  .byte 0
score:  .byte 0
timer:  .byte 0
shared: .byte 0
