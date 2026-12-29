// A tune in the shape a PSID holds: init at the load address, play three bytes on.
// init sets the volume from the song number in A; play steps a frequency once a frame.
*= $1000
init:   jmp start
play:   inc freq
        lda freq
        sta $d401
        rts
start:  and #$0f
        ora #$10
        sta $d418
        lda #$00
        sta freq
        rts
freq:   .byte 0
