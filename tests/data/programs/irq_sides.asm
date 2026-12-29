// irq sides: which side of the program each routine runs on.
// - `irq` jumps through `part` to `intro_a` or `intro_b`: targets of an indirect jump that only
//   the interrupt reaches, so interrupt code only;
// - `irq` plays three voices through `vptr` (`jsr vgo`, `vgo: jmp (vptr)`), loaded from `vfn`
//   by an index nothing bounds; the `modes` table follows `vfn`, so a guessed bound runs on
//   into `mode_a` and `mode_b`;
// - `both_sub` is called by the main loop and by the interrupt;
// - once the intro is done the interrupt is off and `game` reuses `part` for a dispatch of its
//   own (loaded from `modes` and jumped through at once) to `mode_a` or `mode_b`, which call
//   `game_only`: main line only;
// - fire in the interrupt restarts the program: `restart` resets the stack and jumps to `start`,
//   so the main line starts again there (the interrupt never returns).
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #<intro_a
        sta part
        lda #>intro_a
        sta part+1
        lda #0
        sta done
        lda #1
        sta $d01a
        cli
wait:   jsr both_sub
        lda done
        beq wait
        sei
        lda #0
        sta $d01a
game:   jsr both_sub
        lda $02
        and #1
        asl
        tax
        lda modes,x
        sta part
        lda modes+1,x
        sta part+1
        jmp (part)
mode_a: jsr game_only
        jmp game
mode_b: inc $0401
        jsr game_only
        jmp game
game_only:
        lda $d012
        sta $04
        lda $04
        sta $0420
        lda $d011
        sta $04
        lda $04
        sta $0421
        rts
both_sub:
        inc $0428
        rts
restart:
        ldx #$ff
        txs
        jmp start
irq:    pha
        txa
        pha
        tya
        pha
        asl $d019
        jsr both_sub
        ldx #2
vloop:  txa
        asl
        tay
        lda vfn,y
        sta vptr
        lda vfn+1,y
        sta vptr+1
        jsr vgo
        dex
        bpl vloop
        jmp (part)
intro_a:
        inc $d020
        lda $dc00
        and #$10
        bne next
        jmp restart
next:   lda #<intro_b
        sta part
        lda #>intro_b
        sta part+1
        jmp irq_end
intro_b:
        inc $0400
        lda #1
        sta done
        lda #<intro_a
        sta part
        lda #>intro_a
        sta part+1
irq_end:
        pla
        tay
        pla
        tax
        pla
        rti
vgo:    jmp (vptr)
v1:     inc $0410
        rts
v2:     inc $0411
        rts
v3:     inc $0412
        rts
vfn:    .word v1, v2, v3
modes:  .word mode_a, mode_b
part:   .word 0
vptr:   .word 0
done:   .byte 0
