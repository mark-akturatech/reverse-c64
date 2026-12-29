// proposals: 64 bytes at $1000, where the VIC-II sees the character ROM in banks 0 and 2
BasicUpstart2(start)
start:  lda shape
        rts
        * = $1000
shape:  .fill 64, i
