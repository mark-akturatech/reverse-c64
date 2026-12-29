// run profile: a back buffer at $3000 is filled while $D018 shows the screen at $0400, then
// shown ($D018 = $C5) and written again by another store
BasicUpstart2(start)
start:  ldx #0
fill:   lda #1
        sta $3000,x
        sta $3100,x
        sta $3200,x
        sta $32e8,x
        inx
        bne fill
        lda #$c5
        sta $d018
        lda #2
        sta $3000
idle:   jmp idle
