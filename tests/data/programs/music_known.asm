// split_music: a small player written for the test (signature `player.music_test`, template
// in tests/data/kb/tables/player_layouts.json). A song is an order list of pattern numbers
// ($FF: start again); a pattern is (note, instrument) pairs ($00: end); an instrument is an
// attack/decay and a sustain/release byte; a note indexes the frequency table
BasicUpstart2(start)
.label ord = $fb
.label pat = $fd
start:  lda #0
        jsr player
        jsr player+3
        rts
        * = $1000 "player"
player: jmp init
        jmp play
init:   tax
        lda songs_lo,x
        sta ord
        lda songs_hi,x
        sta ord+1
        lda #0
        sta pos
        sta step
        lda #$0f
        sta $d418
        rts
play:   ldy pos
        lda (ord),y
        cmp #$ff
        bne !+
        lda #0
        sta pos
        tay
        lda (ord),y
!:      tax
        lda patt_lo,x
        sta pat
        lda patt_hi,x
        sta pat+1
        ldy step
        lda (pat),y
        bne !+
        inc pos
        lda #0
        sta step
        rts
!:      tax
        lda freq_lo,x
        sta $d400
        lda freq_hi,x
        sta $d401
        iny
        lda (pat),y
        tax
        lda ins_ad,x
        sta $d405
        lda ins_sr,x
        sta $d406
        lda #$11
        sta $d404
        inc step
        inc step
        rts
pos:    .byte 0
step:   .byte 0
songs_lo: .byte <order0
songs_hi: .byte >order0
patt_lo: .byte <patt0, <patt1
patt_hi: .byte >patt0, >patt1
freq_lo: .byte 0, $17, $27, $39, $4b, $5f, $74, $8a
freq_hi: .byte 0, $11, $12, $13, $14, $15, $16, $17
ins_ad: .byte $09, $28
ins_sr: .byte $a0, $f4
order0: .byte 0, 1, 0, $ff
patt0:  .byte 1, 0, 3, 1, 5, 0, 0
patt1:  .byte 7, 1, 6, 1, 4, 0, 2, 1, 0
