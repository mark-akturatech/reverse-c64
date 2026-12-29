// routine context: the entry installs an IRQ handler, calls `init` once, then loops calling
// `frame` and `run`; `run` is a three-state compare chain whose value-2 handler calls `draw`;
// the handler calls `tick`; `init` writes `mode` first and calls `peek`, which reads `seed` first
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
        jsr init
loop:   jsr frame
        jsr run
        jmp loop
init:   lda #0
        sta mode
        jsr peek
        lda mode
        rts
peek:   lda seed
        sta $d020
        rts
frame:  inc counter
        rts
irq:    jsr tick
        jmp $ea31
tick:   inc ticks
        rts
run:    lda mode
        cmp #0
        beq ha
        cmp #1
        beq hb
        cmp #2
        bne other
        jmp hd
other:  jmp hc
ha:     lda #1
        sta mode
        rts
hb:     lda #2
        sta mode
        rts
hc:     rts
hd:     jsr draw
        lda #0
        sta mode
        rts
draw:   lda #1
        sta $0400
        rts
mode:   .byte 0
seed:   .byte 7
counter: .byte 0
ticks:  .byte 0
