// stream_languages and render/languages: two players that share one fetch pointer, as in a game
// whose title tune and effects never play together. The tune: $FF end, $FE next pattern, $FB
// sets the time of a note, $FC strikes the note again, $00 a rest, else a frequency (high byte
// first). The effects: $FF end (clears the cell that has the player called), $FE start again at
// the address kept in two cells, $00 gate off, else frames, AD, SR, frequency (low byte first)
// and control
BasicUpstart2(start)
.label np = $3d          // pattern pointer
.label lp = $2d          // sequence pointer
.label vp = $fd          // the voice's registers
start:  ldy #1
i1:     lda seqs,y       // both pointers a byte at a time
        sta lp,y
        lda firsts,y
        sta np,y
        dey
        bpl i1
        lda #$21
        sta wave
tune:   jsr play
        lda $dc01
        bne tune
        ldx #0
        lda $dc00
        and #3
        asl
        tay
        lda moves,y      // the effect's address goes through two cells
        sta again
        lda moves+1,y
        sta again+1
        jsr begin
game:   jsr effects
        lda $dc00
        and #1
        beq hit
        lda $dc00
        and #2
        beq ready
        jmp game
hit:    lda $dc01        // table: two addresses
        and #1
        asl
        tay
        lda hits,y
        sta np
        lda hits+1,y
        sta np+1
        jmp mark
ready:  ldx $dc01        // a table nothing bounds, and bytes behind it read with the same index
        ldy picks,x
        lda more,y
        sta again
        lda more+1,y
        sta again+1
        lda more+4,y
        sta $d020
        lda #<last       // constant
        sta np
        lda #>last
        sta np+1
mark:   lda #1
        sta busy
        lda bend         // a byte inside a pattern
        clc
        adc #8
        sta $d401
        jmp game
begin:  lda again
        sta np
        lda again+1
        sta np+1
        lda #1
        sta busy
        rts
voice:  lda vtab
        sta vp
        lda vtab+1
        sta vp+1
        rts
play:   jsr voice
        lda left
        beq cmd
        dec left
        rts
cmd:    jsr fetch
        cmp #$ff
        bne c1
        lda #0
        ldy #4
        sta (vp),y
        rts
c1:     cmp #$fe
        bne c2
        jsr nextp
        jmp cmd
c2:     cmp #$fb
        beq settime
        cmp #0
        beq rest
        cmp #$fc
        beq strike
        pha
        ldy #4
        lda wave
        and #$fe
        sta (vp),y
        ldy #1
        pla
        sta (vp),y
        jsr fetch
        ldy #0
        sta (vp),y
        jmp gate
settime:
        jsr fetch
        sta time
        jmp cmd
rest:   ldy #4
        sta (vp),y
        jmp done
strike: ldy #4
        lda wave
        and #$fe
        sta (vp),y
gate:   ldy #4
        lda wave
        sta (vp),y
done:   lda time
        sta left
        rts
fetch:  ldy #0
        lda (np),y
        inc np
        bne f1
        inc np+1
f1:     rts
nextp:  ldy #0
        lda (lp),y
        sta np
        iny
        lda (lp),y
        sta np+1
        lda lp
        clc
        adc #2
        sta lp
        bcc n1
        inc lp+1
n1:     rts
effects:
        lda busy
        beq e1
        jsr effect
e1:     rts
effect: jsr voice
        lda frames
        beq ecmd
        dec frames
        bne e1
ecmd:   jsr fetch
        cmp #$fe
        beq loop
        cmp #$ff
        beq over
        cmp #0
        bne enote
        ldy #4
        sta (vp),y
        jmp ecmd
enote:  sta frames
        jsr fetch
        ldy #5
        sta (vp),y
        jsr fetch
        ldy #6
        sta (vp),y
        jsr fetch
        ldy #0
        sta (vp),y
        jsr fetch
        ldy #1
        sta (vp),y
        jsr fetch
        ldy #4
        sta (vp),y
        rts
loop:   lda again
        sta np,x
        lda again+1
        sta np+1,x
        jmp ecmd
over:   ldy #4
        lda #0
        sta (vp),y
        sta busy
        sta frames
        rts
vtab:   .word $d400
again:  .word 0
time:   .byte 0
left:   .byte 0
busy:   .byte 0
frames: .byte 0
wave:   .byte 0
seqs:   .word seq
firsts: .word pat1
moves:  .word walk, fly, crawl
        .word $0002      // no address: the table ends before it
hits:   .word hit1, hit2
picks:  .byte 0, 2, 0, 2
more:   .word walk, fly
        .byte $f7, $c5, $f7, $e6, $d9
seq:    .word pat2, pat2, pat3
pat1:   .byte $fb, 7, $11, $c3, $10, $c3, $0f, $d2, $0e, $ef, $fe
pat2:   .byte $00, $17, $b5, $fc, $fc, $1c, $31, $fe
pat3:   .byte $fb, 14, $17, $d3, $1c, $55, $ff // the same two notes detuned
walk:   .byte $00, 8, $34, $00, $20, $03, $81, $fe
fly:    .byte $00, 4, $00, $40, $60, $08, $81, $00, $fe
crawl:  .byte 8, $70, $00, $c0, $07, $21, $fe
hit1:   .byte $00, 18, $08, $00, $c4
bend:   .byte $07, $41, $ff
hit2:   .byte $00, 18, $08, $00, $d0, $3b, $43, $ff
last:   .byte $00, 128, $03, $00, $00, $23, $11, $ff
